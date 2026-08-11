#!/usr/bin/env python3
"""
query_mutation.py — Fuzz harness for the CausalChainRecorder query surface.

Targets §2 (why/tree), §3 (attribute), §5 (plugin path), §8 (type-confusion) of
cycle_44/adversary/VULN_AUDIT.md.

NOTE on spec coverage (per audit §2a / F-09 Info):
  The card body references a `query()` method, but CausalChainRecorder does NOT
  have one. The public query surface is: why(), tree(), attribute(). This
  harness fuzzes the real public API and records the spec-coverage gap in its
  report header so downstream consumers know.

Approach: for each of >=1000 trials,
  1. Build a clean 100-entry chain (recorder).
  2. Pick a random mutation: delete entry, swap two entries, set entry.outcome
     to a non-string (None, list, dict, object), set entry.context to CTL
     bytes, set entry.tool to None, corrupt entry.index to a wrong int,
     duplicate an entry, etc.
  3. Call why(index=X), why(outcome=Y), tree(), attribute(tool=Z) and assert
     they don't crash.
  4. For why(outcome=...) we EXPECT crashes per F-01 (AttributeError on
     non-string outcome) — record them as EXPECTED crashes with status='expected_crash'
     so the report distinguishes them from unexpected regressions.

Each call is wrapped in a thread with a per-input timeout. Output: JSONL report.

Usage:
  python3 query_mutation.py [--seed 42] [--trials 1100] [--timeout 2.0]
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
# Mutations
# ---------------------------------------------------------------------------

NON_STRING_OUTCOMES = [
    None,
    ["a", "b"],
    {"k": "v"},
    42,
    3.14,
    True,
    object(),
    ("tup", "le"),
    b"bytes",
]
CTL_BYTES = ["\x00", "\x07", "\x1b", "\x7f"]


def _build_clean_chain(recorder: CausalChainRecorder, n: int = 100) -> None:
    for i in range(n):
        recorder.record(
            tool=f"tool_{i % 5}",
            input_context=f"ctx_{i}",
            reasoning=f"rsn_{i}",
            args={"i": i, "nested": {"k": i}},
            outcome="found" if i % 2 == 0 else "ok",
            output=f"out_{i}",
        )


def _mutate(recorder: CausalChainRecorder, rng: random.Random) -> tuple[str, dict]:
    """Apply one random mutation to recorder._chain. Returns (mutation_name, meta)."""
    chain = recorder._chain
    if not chain:
        return ("noop_empty", {})
    kind = rng.randint(0, 9)

    if kind == 0:
        # delete a random entry
        i = rng.randrange(len(chain))
        del chain[i]
        return ("delete_entry", {"index": i})
    if kind == 1:
        # swap two entries
        a, b = rng.sample(range(len(chain)), 2)
        chain[a], chain[b] = chain[b], chain[a]
        return ("swap_entries", {"a": a, "b": b})
    if kind == 2:
        # corrupt outcome to non-string (F-01)
        i = rng.randrange(len(chain))
        new = rng.choice(NON_STRING_OUTCOMES)
        chain[i]["outcome"] = new
        return ("corrupt_outcome", {"index": i, "new_type": type(new).__name__})
    if kind == 3:
        # corrupt context with CTL bytes
        i = rng.randrange(len(chain))
        chain[i]["context"] = "ctx_" + rng.choice(CTL_BYTES) + "_X"
        return ("corrupt_context_ctl", {"index": i})
    if kind == 4:
        # corrupt tool to None / non-string
        i = rng.randrange(len(chain))
        chain[i]["tool"] = None
        return ("corrupt_tool_none", {"index": i})
    if kind == 5:
        # corrupt index field
        i = rng.randrange(len(chain))
        chain[i]["index"] = rng.choice([-1, 999, "str", None, 1.5])
        return ("corrupt_index_field", {"index": i, "new": repr(chain[i]["index"])})
    if kind == 6:
        # duplicate an entry
        i = rng.randrange(len(chain))
        chain.append(dict(chain[i]))
        return ("duplicate_entry", {"src_index": i})
    if kind == 7:
        # set args to deeply nested (F-02 — affects export(), tree()'s _format_args(repr), etc.)
        i = rng.randrange(len(chain))
        d: dict = {"leaf": 1}
        depth = rng.choice([200, 500, 800, 1200])
        for _ in range(depth):
            d = {"k": d}
        chain[i]["args"] = d
        return ("deep_args", {"index": i, "depth": depth})
    if kind == 8:
        # set args to non-JSON-serializable (F-04)
        class WeirdObj:
            pass
        i = rng.randrange(len(chain))
        chain[i]["args"] = {"obj": WeirdObj()}
        return ("non_json_args", {"index": i})
    # kind == 9: no-op (control case — clean chain)
    return ("noop", {})


def _pick_query(recorder: CausalChainRecorder, rng: random.Random) -> tuple[str, tuple, dict]:
    """Pick a query method to run. Returns (name, args, meta)."""
    chain = recorder._chain
    if not chain:
        # Build minimal chain for some queries
        recorder.record("t", "c", "r", outcome="found")
        chain = recorder._chain
    kind = rng.randint(0, 3)
    if kind == 0:
        # why(outcome=...)
        outcome = rng.choice(["found", "ok", "X", "nonexistent", ""])
        return ("why_outcome", (outcome,), {"outcome": outcome})
    if kind == 1:
        # why(index=...)
        idx = rng.choice([-1, 0, len(chain) // 2, len(chain) - 1, len(chain)])
        return ("why_index", (idx,), {"index": idx})
    if kind == 2:
        # tree() — no args; supports session_id kwarg too
        return ("tree", (), {})
    # attribute(tool=...)
    tool = rng.choice(["tool_0", "tool_1", "nope", None, 42, ""])
    return ("attribute_tool", (tool,), {"tool": tool})


# ---------------------------------------------------------------------------
# Per-call runner
# ---------------------------------------------------------------------------

def _run_query(recorder: CausalChainRecorder, qname: str, qargs: tuple, qmeta: dict,
               expected_crash_for_outcome_corrupt: bool, timeout_s: float) -> dict:
    box: dict = {}
    def _target():
        t0 = time.perf_counter()
        try:
            if qname == "why_outcome":
                res = recorder.why(outcome=qargs[0])
            elif qname == "why_index":
                res = recorder.why(index=qargs[0])
            elif qname == "tree":
                res = recorder.tree()
            elif qname == "attribute_tool":
                res = recorder.attribute(tool=qargs[0])
            else:
                raise AssertionError(f"unknown qname {qname}")
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "ok"
            box["result_count"] = len(res) if hasattr(res, "__len__") else 1
            box["latency_ms"] = latency
        except Exception as e:  # noqa: BLE001
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "crash"
            box["exc_class"] = type(e).__name__
            box["exc_msg"] = f"{type(e).__name__}: {e}"
            box["latency_ms"] = latency

    th = threading.Thread(target=_target, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        box["status"] = "hang"
        box["exc_class"] = "Hang"
        box["exc_msg"] = f"timeout after {timeout_s}s"
        box["latency_ms"] = timeout_s * 1000.0

    status = box.get("status", "crash")
    # Mark F-01 expected crashes
    if expected_crash_for_outcome_corrupt and status == "crash" and box.get("exc_class") == "AttributeError":
        status = "expected_f01"
    return {
        "status": status,
        "exc_class": box.get("exc_class", ""),
        "exc_msg": box.get("exc_msg", ""),
        "latency_ms": round(box.get("latency_ms", 0.0), 3),
        "result_count": box.get("result_count", 0),
    }


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv: list[str]) -> int:
    seed = 42
    n_trials = 1100
    timeout_s = 2.0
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
    recorder = CausalChainRecorder(session_id=f"FUZZ_QM_{seed}")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = REPORTS / f"query_mutation_{timestamp}.jsonl"

    counts = {"ok": 0, "crash": 0, "hang": 0, "expected_f01": 0}
    exception_classes: dict[str, int] = {}
    latencies: list[float] = []
    written = 0
    last_mutation = ("noop_empty", {})
    started = time.perf_counter()

    with report_path.open("w", encoding="utf-8") as fh:
        # First line is a header record documenting the spec gap
        header = {
            "kind": "header",
            "harness": "query_mutation",
            "seed": seed,
            "trials": n_trials,
            "spec_coverage_note": (
                "CausalChainRecorder has no query() method (audit F-09). "
                "This harness fuzzes the real public query API: why(outcome=), "
                "why(index=), tree(), attribute(tool=)."
            ),
            "expected_crashes": (
                "why(outcome=...) will raise AttributeError if any chain entry "
                "has outcome=None (audit F-01 Critical). These are recorded as "
                "'expected_f01' to distinguish them from unexpected regressions."
            ),
        }
        fh.write(json.dumps(header, ensure_ascii=False) + "\n")
        written += 1

        for trial in range(n_trials):
            # Rebuild a fresh chain for each trial to avoid mutation drift
            recorder = CausalChainRecorder(session_id=f"FUZZ_QM_{seed}_{trial}")
            _build_clean_chain(recorder, n=100)
            # Apply a random mutation (sometimes none)
            mut_name, mut_meta = _mutate(recorder, rng)
            last_mutation = (mut_name, mut_meta)
            # Pick a query
            qname, qargs, qmeta = _pick_query(recorder, rng)

            # If we corrupted outcome, why_outcome() with a real-looking outcome
            # is expected to crash (F-01). Mark it.
            expected_f01 = (
                mut_name == "corrupt_outcome"
                and qname == "why_outcome"
                and qargs[0] not in (None,)
            )

            res = _run_query(recorder, qname, qargs, qmeta, expected_f01, timeout_s)
            counts[res["status"]] = counts.get(res["status"], 0) + 1
            if res["status"] in ("crash", "hang", "expected_f01"):
                cls = res["exc_class"] or "unknown"
                exception_classes[cls] = exception_classes.get(cls, 0) + 1
            latencies.append(res["latency_ms"])

            rec = {
                "kind": "trial",
                "iter": trial,
                "seed": seed,
                "mutation": mut_name,
                "mutation_meta": mut_meta,
                "query": qname,
                "query_meta": qmeta,
                "chain_len": len(recorder._chain),
                "exception_class": res["exc_class"],
                "exception_message": res["exc_msg"],
                "traceback_short": "",  # only written on crash; suppressed to keep file compact
                "latency_ms": res["latency_ms"],
                "status": res["status"],
                "result_count": res["result_count"],
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            written += 1

    elapsed = time.perf_counter() - started
    p95 = sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0.0

    summary = {
        "harness": "query_mutation",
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
