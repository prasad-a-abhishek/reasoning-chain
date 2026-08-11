# Fuzz Harnesses — cycle_44/adversary (card 02)

Three Python-stdlib-only fuzz harnesses targeting `CausalChainRecorder`. Each
generates >=1000 seeded random inputs (default `seed=42`), wraps each call in a
thread with a per-input timeout, classifies the result (ok / crash / hang /
expected_f01 / divergence), and writes a structured JSONL report.

Reproduce from a clean clone:

```bash
cd /root/projects/reasoning-chain
python3 cycle_44/adversary/harnesses/chain_exhaustion.py
python3 cycle_44/adversary/harnesses/query_mutation.py
python3 cycle_44/adversary/harnesses/export_roundtrip.py
```

Reports land in `reports/<harness>_<UTC-timestamp>.jsonl`.

## Harnesses

| File | Target | Adversarial surfaces (per VULN_AUDIT.md) | What it fuzzes |
|---|---|---|---|
| `chain_exhaustion.py` | `CausalChainRecorder.record()` | §1, §4, §7, §8 | CTL/unicode bytes, prototype-pollution keys, 100k+ char strings, deep-nested args, non-string types, special floats, 10k-key dicts, non-JSON-serializable objects |
| `query_mutation.py` | `why()` / `tree()` / `attribute()` | §2, §3, §5, §8 | 100-entry chain then mutate (delete/swap/corrupt outcome to None/corrupt index/etc.) + query. F-01 `AttributeError` is tagged `expected_f01`. NOTE: there is no `query()` method on the class (audit F-09) — we fuzz the actual public query API. |
| `export_roundtrip.py` | `export()` -> `json.loads()` -> re-record -> compare | §4, §1, §6, §7 | chain sizes [1, 10, 100, 1000], random adversarial entries, full round-trip with `why()` comparison |

Each harness accepts `--seed N`, `--inputs`/`--trials N`, `--timeout SECONDS`.
All three exit 0; the JSONL reports hold the actual findings.

## Common guarantees

- **stdlib only**: no `hypothesis`, `atheris`, `fuzzingbook`, etc. — pure
  `random` + `threading` + `json`.
- **seeded by default** (`seed=42`) — re-running is byte-deterministic except
  for the report filename timestamp.
- **per-input timeout** — `threading.Thread(daemon=True) + join(timeout)`.
  Cannot kill a hung thread in Python, but daemon=True means the harness exits
  cleanly when the main thread finishes.
- **JSONL schema**: one JSON object per `{iter, seed, input, exception_class,
  exception_message, traceback_short, latency_ms, status, ...}` — header row
  first, then trial rows.
- **invariant checks**: `chain_exhaustion.py` verifies `recorder._index`
  increments correctly and the last entry's `index` field equals
  `_index - 1`. `export_roundtrip.py` compares `why(outcome=...)` between
  original and round-tripped recorder for 4 representative outcomes.

## Spec coverage note (query_mutation.py)

The card body asked for a `query()`-method fuzz harness, but
`CausalChainRecorder` does not expose a `query()` method — see audit finding
F-09 (Info). `query_mutation.py` fuzzes the real public query API (`why()`,
`tree()`, `attribute()`) and writes the gap into the report header so
downstream consumers know.

## Re-verify after a fix

After fixing any finding, re-run all three harnesses and compare the new
JSONL against the baseline (the committed reports). All three should still
exit 0; the `crash`, `divergence`, and `expected_f01` counts should drop.
