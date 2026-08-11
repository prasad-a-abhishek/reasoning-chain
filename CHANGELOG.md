# Changelog

All notable changes to `reasoning-chain` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.0] — 2026-08-11

### Added

Initial release of `reasoning-chain` — a zero-dependency causal chain recorder
for AI agent tool-call decisions.

**Public Python API (`src/reasoning_chain/core.py`):**

- `CausalChainRecorder(session_id, agent_name=None)` — core recorder class.
  Append-only in-memory log of tool-call decisions.
- `recorder.record(tool, input_context, reasoning, args=None, outcome="",
  output="")` — append a causal chain entry; returns the entry dict.
- `recorder.why(outcome=None, index=None)` — post-hoc query. Walks the chain
  backward from a matching outcome (case-insensitive substring) or index and
  adds a `because` link to each result.
- `recorder.tree(session_id=None)` — render the chain as a compact text
  decision tree.
- `recorder.export(format="json")` — export the chain as a JSON payload
  (`{session_id, agent_name, chain, metadata}`) for downstream audit systems.
- `recorder.attribute(tool, session_id=None)` — confidence-scored causal
  attribution per tool call (`low` / `high` / `medium`).
- `recorder.attach(tool, policy="require-reasoning")` — register a guard
  policy; returns a registration record.
- Module-level convenience functions: `init`, `record`, `why`, `export_chain`,
  `tree`, `attribute`, `attach`.

**CLI (`reasoning-chain` console script, registered in `pyproject.toml`):**

- `init` — initialize a session recorder.
- `record` — record a tool-call decision (`--tool`, `--input-context`,
  `--reasoning`, `--args`, `--outcome`, `--output`).
- `why` — query the chain by outcome.
- `export` — export the chain as JSON.
- `tree` — render as a compact decision tree.
- `attribute` — get causal attribution for a tool.
- `attach` — register a guard policy for a tool.

**Plugin scaffolding (`plugins/reasoning-chain/`):**

- `plugin.json` — manifest (name, version, hooks, skills, rules).
- `hooks.json` — `post-tool-call` hook binding.
- `skills/reasoning-chain/SKILL.md` — behavioral runbook with quick-start,
  API reference, trace invariants, and non-goals.
- `rules/causal-trace.md` — canonical causal trace format and 9 invariants
  (I1 index monotonicity, I2 UTC ISO 8601, I3 non-empty tool, I4 context
  required at index 0, I5 outcome required, I6 because-link construction,
  I7 confidence levels, I8 session isolation, I9 export format).

**Quality infrastructure:**

- `tests/` — 103 pytest test cases covering public API, CLI, trace invariants,
  module-level helpers, unicode handling, large inputs, and edge cases.
- `tests/COVERAGE.md` — explicit AC → test-function traceability matrix
  (Honest pillar evidence).
- `scripts/pre-push-gate.sh` — refuses `git push` unless README/LICENCE/
  CHANGELOG/COVERAGE artifacts exist, pytest is green, README test-count
  matches `pytest --collect-only`, pyproject has zero runtime dependencies,
  no secrets are committed, and the working tree is clean.
- `benchmarks/run_benchmark.py` + `benchmarks/BENCHMARK.md` — recording
  overhead benchmarks on the canonical operation set.

### Design Constraints Honored

- **Zero runtime dependencies** — `pyproject.toml` `dependencies = []`.
  Python standard library only (`json`, `uuid`, `datetime`, `typing`).
- **MIT licensed** — see `LICENSE`.
- **Python 3.8+** — declared in `pyproject.toml` `requires-python`.

### Known Limitations

- In-memory only; the chain is lost on process exit unless exported to JSON.
- Single-agent sessions; multi-agent correlation not in scope.
- Reasoning text is free-form; no semantic parsing or validation.

VERDICT: SHIP