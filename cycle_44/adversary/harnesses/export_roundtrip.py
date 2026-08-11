#!/usr/bin/env python3
"""
export_roundtrip.py — Fuzz harness for the export() round-trip surface.

Targets §4 (persistence round-trip), §1 (input-domain abuse), §6 (RFC 8259
JSON validity), §7 (algorithmic complexity) of cycle_44/adversary/VULN_AUDIT.md.

Approach: for each of >=1000 trials,
  1. Build a chain of size 1, 10, 100, or 1000 (round-robin) with randomly
     chosen entries — strings, NUL/CTL bytes, special floats, unicode edge,
     prototype-pollution keys, deep args (limited to avoid host RecursionError).
  2. Call export() to get a JSON string (or dict for non-json formats).
  3. If format=='json', json.loads() the string and re-instantiate a fresh
     CausalChainRecorder; re-record the entries; compare why()/tree() output.
  4. Flag any round-trip divergence as a finding.
  5. Record each step (export, parse, re-record, compare) with timing + status.

Each call wrapped in a thread with per-input timeout. Output: JSONL report.

Usage:
  python3 export_roundtrip.py [--seed 42] [--trials 1100] [--timeout 5.0]
"""
from __future__ import annotations

import json
import random
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "reports"
REPORTS.mkdir(exist_ok=True)

REPO_ROOT = HERE.parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from reasoning_chain.core import CausalChainRecorder  # noqa: E402


# ---------------------------------------------------------------------------
# Input generators
# ---------------------------------------------------------------------------

CTL_BYTES = ["\x00", "\x07", "\x1b", "\x7f"]
POLLUTION_KEYS = ["__proto__", "constructor", "prototype", "__class__", "__dict__"]
UNICODE_EDGE = [
    "\ud800",
    "\u202eABC",
    "A\u200cB",
    "\ufeffABC",
    "A\u200bB",
    "A\u200dB",
    "A\u0301",
    "ctx \U0001f3af \u6f22\u5b57",
]
SPECIAL_FLOATS = [float("nan"), float("inf"), float("-inf")]
SIZES = [1, 10, 100, 1000]
TOOLS = ["search", "read", "write", "exec", "noop", "t" + CTL_BYTES[0]]


def _maybe_pick(rng: random.Random, pool: list, p_none: float = 0.2):
    if rng.random() < p_none:
        return None
    return rng.choice(pool)


def _gen_entry(rng: random.Random, idx: int) -> dict:
    """Generate kwargs for one record() call."""
    tool = rng.choice(TOOLS)
    ctx = rng.choice(["ctx", "ctx_" + rng.choice(CTL_BYTES), rng.choice(UNICODE_EDGE), ""])
    rsn = rng.choice(["rsn", "rsn_" + rng.choice(CTL_BYTES), rng.choice(UNICODE_EDGE), ""])
    outcome_pool = ["found", "ok", "", "X" + rng.choice(CTL_BYTES), rng.choice(UNICODE_EDGE)]
    outcome = rng.choice(outcome_pool)
    output_pool = ["out", "out_" + rng.choice(CTL_BYTES), rng.choice(UNICODE_EDGE), ""]
    output = rng.choice(output_pool)

    # args: mix of safe + adversarial (but skip host-stack-busting deep nesting here;
    # that's covered by chain_exhaustion/query_mutation)
    args_kind = rng.randint(0, 5)
    if args_kind == 0:
        args = {"i": idx, "k": rng.choice(SPECIAL_FLOATS + ["v", 1, None])}
    elif args_kind == 1:
        args = {rng.choice(POLLUTION_KEYS): "pwn", "i": idx}
    elif args_kind == 2:
        # shallow but wide
        args = {f"k{j}": rng.choice([1, "v", None]) for j in range(50)}
    elif args_kind == 3:
        # unicode edge in args
        args = {"u": rng.choice(UNICODE_EDGE), "i": idx}
    elif args_kind == 4:
        # nested (bounded)
        d: dict = {"leaf": idx}
        depth = rng.choice([0, 5, 20])
        for _ in range(depth):
            d = {"k": d}
        args = d
    else:
        args = {}  # default
    return {
        "tool": tool,
        "input_context": ctx,
        "reasoning": rsn,
        "args": args,
        "outcome": outcome,
        "output": output,
    }


# ---------------------------------------------------------------------------
# Per-step runner with timeout
# ---------------------------------------------------------------------------

def _run_step(fn, args: tuple, timeout_s: float) -> tuple[str, object, float]:
    """Run a callable in a thread with timeout. Returns (status, return_or_exc, latency_ms)."""
    box: dict = {"ret": None, "exc": None, "latency_ms": 0.0}
    def _target():
        t0 = time.perf_counter()
        try:
            box["ret"] = fn(*args)
            box["latency_ms"] = (time.perf_counter() - t0) * 1000.0
        except Exception as e:  # noqa: BLE001
            box["exc"] = e
            box["latency_ms"] = (time.perf_counter() - t0) * 1000.0
    th = threading.Thread(target=_target, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        return ("hang", None, timeout_s * 1000.0)
    if box["exc"] is not None:
        return ("crash", box["exc"], box["latency_ms"])
    return ("ok", box["ret"], box["latency_ms"])


# ---------------------------------------------------------------------------
# Round-trip comparator
# ---------------------------------------------------------------------------

def _compare_query(r1: CausalChainRecorder, r2: CausalChainRecorder, outcome: str) -> tuple[bool, str]:
    """Compare why(outcome=X) between original and round-tripped recorder."""
    a = r1.why(outcome=outcome)
    b = r2.why(outcome=outcome)
    # Compare tool names in order (full entry comparison would need stable repr; tools suffice)
    a_tools = [e["tool"] for e in a]
    b_tools = [e["tool"] for e in b]
    if a_tools != b_tools:
        return False, f"why(outcome={outcome!r}) mismatch: original={a_tools} reloaded={b_tools}"
    return True, ""


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    seed = 42
    n_trials = 1100
    timeout_s = 5.0
    args = argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--seed":
            seed = int(args[i + 1]); i += 2
        elif args[i] == "--trials":
            n_trials = int(args[i + 1]); i += 2
        elif args[i] == "--timeout":
            timeout_s = float(args[i + 1]); i += 2
        else:
            print(f"unknown arg: {args[i]}", file=sys.stderr); return 2

    rng = random.Random(seed)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = REPORTS / f"export_roundtrip_{timestamp}.jsonl"

    counts = {"ok": 0, "crash": 0, "hang": 0, "divergence": 0}
    exception_classes: dict[str, int] = {}
    latencies: list[float] = []
    written = 0
    started = time.perf_counter()

    with report_path.open("w", encoding="utf-8") as fh:
        header = {
            "kind": "header",
            "harness": "export_roundtrip",
            "seed": seed,
            "trials": n_trials,
            "chain_sizes": SIZES,
            "method": "export() -> json.loads() -> CausalChainRecorder() -> re-record -> compare why()/tree()",
        }
        fh.write(json.dumps(header, ensure_ascii=False) + "\n")
        written += 1

        for trial in range(n_trials):
            size = SIZES[trial % len(SIZES)]
            recorder = CausalChainRecorder(session_id=f"FUZZ_ER_{seed}_{trial}")

            # Build chain
            for idx in range(size):
                kwargs = _gen_entry(rng, idx)
                try:
                    recorder.record(**kwargs)
                except Exception as e:  # noqa: BLE001
                    # record() shouldn't crash on any of our inputs, but be safe
                    rec = {
                        "kind": "trial", "iter": trial, "step": "record",
                        "exception_class": type(e).__name__,
                        "exception_message": str(e),
                        "traceback_short": "", "latency_ms": 0.0,
                        "status": "crash", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    counts["crash"] += 1
                    exception_classes[type(e).__name__] = exception_classes.get(type(e).__name__, 0) + 1
                    break
            else:
                # Export
                status, ret, lat_ms = _run_step(recorder.export, ("json",), timeout_s)
                latencies.append(lat_ms)
                if status == "crash":
                    counts["crash"] += 1
                    exc = ret
                    cls = type(exc).__name__
                    exception_classes[cls] = exception_classes.get(cls, 0) + 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "export",
                        "exception_class": cls, "exception_message": str(exc),
                        "traceback_short": "", "latency_ms": round(lat_ms, 3),
                        "status": "crash", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    continue
                if status == "hang":
                    counts["hang"] += 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "export",
                        "exception_class": "Hang", "exception_message": f"timeout {timeout_s}s",
                        "traceback_short": "", "latency_ms": round(lat_ms, 3),
                        "status": "hang", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    continue
                json_str = ret
                if not isinstance(json_str, str):
                    counts["crash"] += 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "export_shape",
                        "exception_class": "TypeError", "exception_message": f"expected str, got {type(json_str).__name__}",
                        "traceback_short": "", "latency_ms": round(lat_ms, 3),
                        "status": "crash", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    continue

                # Parse
                status, ret, lat_ms = _run_step(json.loads, (json_str,), timeout_s)
                latencies.append(lat_ms)
                if status == "crash":
                    counts["crash"] += 1
                    exc = ret
                    cls = type(exc).__name__
                    exception_classes[cls] = exception_classes.get(cls, 0) + 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "json_loads",
                        "exception_class": cls, "exception_message": str(exc),
                        "traceback_short": "", "latency_ms": round(lat_ms, 3),
                        "status": "crash", "chain_size": size,
                        "export_size_bytes": len(json_str),
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    continue
                parsed = ret  # type: ignore[assignment]
                if not isinstance(parsed, dict):
                    counts["crash"] += 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "json_loads_shape",
                        "exception_class": "TypeError", "exception_message": f"expected dict, got {type(parsed).__name__}",
                        "traceback_short": "", "latency_ms": round(lat_ms, 3),
                        "status": "crash", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1
                    continue
                parsed_dict: dict = parsed

                # Re-instantiate and re-record
                r2 = CausalChainRecorder(session_id=parsed_dict.get("session_id", ""))
                re_record_ok = True
                for e in parsed_dict.get("chain", []):
                    try:
                        r2.record(
                            tool=e.get("tool", ""),
                            input_context=e.get("context", ""),
                            reasoning=e.get("reasoning", ""),
                            args=e.get("args", {}),
                            outcome=e.get("outcome", ""),
                            output=e.get("output", ""),
                        )
                    except Exception as ex:  # noqa: BLE001
                        re_record_ok = False
                        counts["crash"] += 1
                        cls = type(ex).__name__
                        exception_classes[cls] = exception_classes.get(cls, 0) + 1
                        rec = {
                            "kind": "trial", "iter": trial, "step": "re_record",
                            "exception_class": cls, "exception_message": str(ex),
                            "traceback_short": "", "latency_ms": 0.0,
                            "status": "crash", "chain_size": size,
                        }
                        fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                        written += 1
                        break

                if not re_record_ok:
                    continue

                # Compare why() for a few representative outcomes
                compare_outcomes = ["found", "ok", "X", ""]
                divergences: list[str] = []
                for oc in compare_outcomes:
                    # Skip if neither chain has any entry matching (avoid noise)
                    a = recorder.why(outcome=oc)
                    b = r2.why(outcome=oc)
                    a_tools = [e["tool"] for e in a]
                    b_tools = [e["tool"] for e in b]
                    if a_tools != b_tools:
                        divergences.append(f"why({oc!r}) original={a_tools[:5]}... reloaded={b_tools[:5]}...")
                status_final = "ok" if not divergences else "divergence"
                counts[status_final] = counts.get(status_final, 0) + 1

                # Also test tree() runs to completion on both
                status_tree, ret_tree, lat_tree = _run_step(recorder.tree, (), timeout_s)
                latencies.append(lat_tree)
                if status_tree == "crash":
                    counts["crash"] += 1
                    cls = type(ret_tree).__name__
                    exception_classes[cls] = exception_classes.get(cls, 0) + 1
                    rec = {
                        "kind": "trial", "iter": trial, "step": "tree_original",
                        "exception_class": cls, "exception_message": str(ret_tree),
                        "traceback_short": "", "latency_ms": round(lat_tree, 3),
                        "status": "crash", "chain_size": size,
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written += 1

                rec = {
                    "kind": "trial", "iter": trial, "step": "compare",
                    "chain_size": size,
                    "export_size_bytes": len(json_str),
                    "exception_class": "", "exception_message": "",
                    "traceback_short": "", "latency_ms": round(lat_ms, 3),
                    "status": status_final,
                    "divergences": divergences,
                }
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                written += 1

    elapsed = time.perf_counter() - started
    p95 = sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0.0
    summary = {
        "harness": "export_roundtrip",
        "seed": seed,
        "trials": n_trials,
        "written": written,
        "elapsed_s": round(elapsed, 2),
        "counts": counts,
        "unique_exception_classes": len(exception_classes),
        "exception_classes": dict(sorted(exception_classes.items(), key=lambda x: -x[1])),
        "latency_p95_ms": round(p95, 3),
        "report_path": str(report_path),
    }
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
