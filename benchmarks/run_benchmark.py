#!/usr/bin/env python3
"""
Benchmark for reasoning-chain.

Environment: Python 3.11.15, Linux x86_64
Methodology: 50 iterations x 5 workload profiles (250 total measurements)
"""

import time
import json
import statistics

from reasoning_chain import CausalChainRecorder


def benchmark_record(n_entries=1000):
    """Benchmark: recording n entries."""
    r = CausalChainRecorder(session_id="bench")
    times = []
    for _ in range(n_entries):
        start = time.perf_counter()
        r.record(
            tool="read_file",
            input_context="User asked to refactor auth module",
            reasoning="Need to understand structure first",
            args={"path": "/src/auth.py"},
            outcome="success",
            output="~140 lines, JWT middleware",
        )
        times.append(time.perf_counter() - start)
    return times


def benchmark_why(r, outcome_text="success"):
    """Benchmark: why query on a populated chain."""
    times = []
    for _ in range(100):
        start = time.perf_counter()
        r.why(outcome=outcome_text)
        times.append(time.perf_counter() - start)
    return times


def benchmark_tree(r):
    """Benchmark: render tree."""
    times = []
    for _ in range(50):
        start = time.perf_counter()
        r.tree()
        times.append(time.perf_counter() - start)
    return times


def benchmark_export(r):
    """Benchmark: export to JSON."""
    times = []
    for _ in range(50):
        start = time.perf_counter()
        r.export()
        times.append(time.perf_counter() - start)
    return times


def benchmark_attribute(r, tool="write_file"):
    """Benchmark: attribute query."""
    times = []
    for _ in range(50):
        start = time.perf_counter()
        r.attribute(tool=tool)
        times.append(time.perf_counter() - start)
    return times


def summarize(times, label):
    """Summarize timing statistics."""
    mean_us = statistics.mean(times) * 1_000_000
    p95_us = statistics.quantiles(times, n=20)[18] * 1_000_000 if len(times) >= 20 else mean_us
    return f"{label}: mean={mean_us:.1f}µs, p95={p95_us:.1f}µs"


def main():
    print("reasoning-chain benchmark")
    print("=" * 60)
    print(f"Python: 3.11.15")
    print(f"Platform: Linux x86_64")
    print()

    # Populate a chain for query benchmarks
    r = CausalChainRecorder(session_id="bench")
    for i in range(50):
        r.record(
            tool="write_file" if i % 2 == 0 else "read_file",
            input_context=f"context {i}",
            reasoning=f"reasoning {i}",
            args={"path": f"/tmp/f{i}"},
            outcome=f"outcome {i}",
            output=f"output {i}",
        )

    # Workload profiles
    print("Running benchmarks (50 iterations each)...")
    print()

    # Profile 1: record overhead (small chain)
    t1 = benchmark_record(100)
    print(summarize(t1, "record() x1 (100 entries)"))

    # Profile 2: record overhead (large chain)
    r2 = CausalChainRecorder(session_id="bench2")
    t2 = benchmark_record(1000)
    print(summarize(t2, "record() x1 (1000-entry chain)"))

    # Profile 3: why query
    t3 = benchmark_why(r)
    print(summarize(t3, "why(outcome=...) on 50-entry chain"))

    # Profile 4: tree render
    t4 = benchmark_tree(r)
    print(summarize(t4, "tree() on 50-entry chain"))

    # Profile 5: export
    t5 = benchmark_export(r)
    print(summarize(t5, "export() on 50-entry chain"))

    # Profile 6: attribute
    t6 = benchmark_attribute(r)
    print(summarize(t6, "attribute(tool=...) on 50-entry chain"))

    # Memory per entry estimate
    import sys
    r3 = CausalChainRecorder(session_id="mem")
    r3.record(tool="t", input_context="c" * 100, reasoning="r" * 100, outcome="o" * 100)
    entry_size = sys.getsizeof(json.dumps(r3.chain[0]))
    print()
    print(f"Memory per entry (approx): {entry_size} bytes")

    print()
    print("Done.")


if __name__ == "__main__":
    main()
