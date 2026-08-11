#!/usr/bin/env python3
"""
chain_exhaustion.py — Fuzz harness for CausalChainRecorder.record().

Targets the input-domain-abuse categories enumerated in cycle_44/adversary/VULN_AUDIT.md
§1 (record), §4 (export's downstream), §7 (algorithmic complexity), §8 (type-confusion).

Generates >=1000 randomized inputs covering:
  - NUL / CTL bytes in tool/context/reasoning/outcome/output strings
  - Prototype-pollution keys in args (Python dicts; just a key, but verify)
  - 100k+ char strings
  - Deeply nested dicts (depth 50, 200, 500, 1000) — F-02 reproducer
  - Non-string types (None, int, float, list, dict, object) for tool/outcome
  - Special floats (NaN, +inf, -inf) — F-06 reproducer
  - 10k-key args dict
  - Zero-width / RTL / combining unicode
  - Large int keys, sentinel sessions

Each call is wrapped in a thread with a per-input timeout. Exceptions are captured
and emitted as a structured JSONL record under reports/.

Usage:
  python3 chain_exhaustion.py [--seed 42] [--inputs 1200] [--timeout 2.0]

Stdlib only. No third-party deps.
"""
from __future__ import annotations

import json
import random
import sys
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORTS = HERE / "reports"
REPORTS.mkdir(exist_ok=True)

# Repo root = two levels up from cycle_44/adversary/harnesses/
REPO_ROOT = HERE.parents[2]
sys.path.insert(0, str(REPO_ROOT / "src"))

from reasoning_chain.core import CausalChainRecorder  # noqa: E402


# ---------------------------------------------------------------------------
# Input generators (each returns a dict of kwargs for record())
# ---------------------------------------------------------------------------

CTL_BYTES = ["\x00", "\x07", "\x1b", "\x1c", "\x7f", "\x9b"]
POLLUTION_KEYS = ["__proto__", "constructor", "prototype", "__class__", "__dict__"]
UNICODE_EDGE = [
    "\ud800",       # lone surrogate
    "\u202eABC",    # RTL override
    "A\u200cB",     # ZWNJ
    "\ufeffABC",    # BOM
    "A\u200bB",     # zero-width space
    "A\u200dB",     # ZWJ
    "A\u0301",      # combining
    "ctx \U0001f3af \u6f22\u5b57",  # emoji + CJK
]
SPECIAL_FLOATS = [float("nan"), float("inf"), float("-inf")]
NON_STR_TYPES_FACTORIES = [
    lambda: None,
    lambda: 42,
    lambda: 3.14,
    lambda: ["a", "b"],
    lambda: {"k": "v"},
    lambda: object(),
    lambda: (1, 2, 3),
    lambda: b"bytes",
    lambda: True,
]


def _nested_dict(depth: int) -> dict:
    """Build a deeply nested dict to depth `depth` (iteratively to avoid host RecursionError)."""
    out: dict = {"leaf": "value"}
    for _ in range(depth):
        out = {"k": out}
    return out


def _many_keys(n: int) -> dict:
    return {f"k{i}": i for i in range(n)}


def _large_string(n: int) -> str:
    return "A" * n


def _maybe_special_string(tools: list[str], rng: random.Random) -> str:
    """Pick a tool name from a mix of weird and normal."""
    choices = (
        tools
        + ["t" + c for c in CTL_BYTES]
        + UNICODE_EDGE
        + [_large_string(rng.choice([1, 100, 10_000, 100_000]))]
    )
    return rng.choice(choices)


def gen_input(rng: random.Random) -> dict:
    """Generate one randomized record() kwargs dict."""
    category = rng.randint(0, 9)
    tool_choices = ["search", "read", "write", "exec", "noop"]
    out: dict = {}

    if category == 0:
        # CTL bytes in strings
        out["tool"] = _maybe_special_string(tool_choices, rng)
        out["input_context"] = "ctx" + rng.choice(CTL_BYTES) + "X"
        out["reasoning"] = "rsn" + rng.choice(CTL_BYTES) + "Y"
        out["args"] = {rng.choice(POLLUTION_KEYS): "pwn"}
    elif category == 1:
        # 100k char strings
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = _large_string(100_000)
        out["reasoning"] = _large_string(50_000)
        out["outcome"] = _large_string(200_000)
        out["args"] = {"big": _large_string(300_000)}
    elif category == 2:
        # Deeply nested args — F-02 surface
        depth = rng.choice([50, 200, 500, 1000, 1500])
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
        out["args"] = _nested_dict(depth)
    elif category == 3:
        # Non-string tool — F-05 surface
        out["tool"] = rng.choice(NON_STR_TYPES_FACTORIES)()
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
    elif category == 4:
        # Special floats in args — F-06 surface
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
        out["args"] = {
            "score": rng.choice(SPECIAL_FLOATS),
            "val": rng.choice(SPECIAL_FLOATS),
        }
    elif category == 5:
        # 10k-key args
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
        out["args"] = _many_keys(10_000)
    elif category == 6:
        # Non-string outcome — F-01 surface (the critical one)
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
        out["outcome"] = rng.choice(NON_STR_TYPES_FACTORIES)()
    elif category == 7:
        # Unicode edge cases
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = rng.choice(UNICODE_EDGE)
        out["reasoning"] = rng.choice(UNICODE_EDGE)
        out["outcome"] = rng.choice(UNICODE_EDGE)
    elif category == 8:
        # Non-JSON-serializable args — F-04 surface
        class WeirdObj:
            pass
        out["tool"] = rng.choice(tool_choices)
        out["input_context"] = "ctx"
        out["reasoning"] = "rsn"
        out["args"] = {"obj": WeirdObj(), "nested": {"o": WeirdObj()}}
    else:
        # Mixed: random combination
        out["tool"] = _maybe_special_string(tool_choices, rng)
        out["input_context"] = rng.choice(CTL_BYTES + UNICODE_EDGE + ["ctx"])
        out["reasoning"] = rng.choice(CTL_BYTES + UNICODE_EDGE + ["rsn"])
        out["args"] = {rng.choice(POLLUTION_KEYS + ["k"]): rng.choice(SPECIAL_FLOATS + ["v", 1, None])}

    return out


# ---------------------------------------------------------------------------
# Per-input runner with timeout
# ---------------------------------------------------------------------------

class _HarnessError(Exception):
    pass


def _run_one(recorder: CausalChainRecorder, kwargs: dict, timeout_s: float) -> tuple[str, str, float]:
    """Run a single record() call in a thread with a timeout. Returns (status, msg, latency_ms).

    status is one of: 'ok', 'crash', 'hang', 'invariant_breach'.
    """
    box: dict = {}

    def _target():
        t0 = time.perf_counter()
        try:
            recorder.record(**kwargs)
            latency = (time.perf_counter() - t0) * 1000.0
            # Invariant: every record() returns an entry with int index == _index - 1
            expected_idx = recorder._index - 1
            last = recorder._chain[-1]
            if last["index"] != expected_idx:
                raise _HarnessError(
                    f"_index invariant broken: last.index={last['index']} != _index-1={expected_idx}"
                )
            box["status"] = "ok"
            box["msg"] = ""
            box["latency_ms"] = latency
        except _HarnessError as e:
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "invariant_breach"
            box["msg"] = str(e)
            box["latency_ms"] = latency
            box["exc_class"] = "_HarnessError"
        except AssertionError as e:
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "crash"
            box["msg"] = f"AssertionError: {e}"
            box["latency_ms"] = latency
            box["exc_class"] = "AssertionError"
        except KeyError as e:
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "crash"
            box["msg"] = f"KeyError: {e}"
            box["latency_ms"] = latency
            box["exc_class"] = "KeyError"
        except Exception as e:  # noqa: BLE001 — harness must catch everything
            latency = (time.perf_counter() - t0) * 1000.0
            box["status"] = "crash"
            box["msg"] = f"{type(e).__name__}: {e}"
            box["latency_ms"] = latency
            box["exc_class"] = type(e).__name__

    th = threading.Thread(target=_target, daemon=True)
    th.start()
    th.join(timeout_s)
    if th.is_alive():
        # Cannot kill the thread in Python; record as hang and move on.
        return ("hang", f"timeout after {timeout_s}s", timeout_s * 1000.0)
    return (
        box.get("status", "crash"),
        box.get("msg", "no box"),
        box.get("latency_ms", 0.0),
    )


# ---------------------------------------------------------------------------
# JSONL report writer
# ---------------------------------------------------------------------------

def _safe_input_repr(kwargs: dict) -> str:
    """Best-effort repr that won't itself crash on hostile input."""
    try:
        return repr(kwargs)[:500]
    except Exception:
        return "<unreprable input>"


def _short_traceback() -> str:
    return traceback.format_exc(limit=3)


def main(argv: list[str]) -> int:
    seed = 42
    n_inputs = 1200
    timeout_s = 2.0
    args = argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--seed":
            seed = int(args[i + 1]); i += 2
        elif args[i] == "--inputs":
            n_inputs = int(args[i + 1]); i += 2
        elif args[i] == "--timeout":
            timeout_s = float(args[i + 1]); i += 2
        else:
            print(f"unknown arg: {args[i]}", file=sys.stderr); return 2

    rng = random.Random(seed)
    recorder = CausalChainRecorder(session_id=f"FUZZ_CE_{seed}")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    report_path = REPORTS / f"chain_exhaustion_{timestamp}.jsonl"

    counts = {"ok": 0, "crash": 0, "hang": 0, "invariant_breach": 0}
    exception_classes: dict[str, int] = {}
    latencies: list[float] = []
    written = 0
    started = time.perf_counter()

    with report_path.open("w", encoding="utf-8") as fh:
        for i in range(n_inputs):
            kwargs = gen_input(rng)
            status, msg, latency_ms = _run_one(recorder, kwargs, timeout_s)
            counts[status] = counts.get(status, 0) + 1
            if status != "ok":
                cls = msg.split(":", 1)[0].strip() if msg else "unknown"
                exception_classes[cls] = exception_classes.get(cls, 0) + 1
            latencies.append(latency_ms)

            rec = {
                "iter": i,
                "seed": seed,
                "input": _safe_input_repr(kwargs),
                "exception_class": "" if status == "ok" else msg.split(":", 1)[0].strip(),
                "exception_message": msg,
                "traceback_short": _short_traceback() if status != "ok" else "",
                "latency_ms": round(latency_ms, 3),
                "status": status,
            }
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            written += 1

    elapsed = time.perf_counter() - started
    p95 = sorted(latencies)[int(len(latencies) * 0.95)] if latencies else 0.0

    summary = {
        "harness": "chain_exhaustion",
        "seed": seed,
        "inputs": n_inputs,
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
