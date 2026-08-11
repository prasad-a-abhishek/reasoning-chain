---
name: reasoning-chain
description: "Zero-dependency causal chain recorder for AI agent tool-call decisions. Attach a trace to every tool call to answer 'why did the agent do X?'"
version: 0.1.0
author: repo-factory
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [reasoning, audit, causal-chain, agent, trace, decision]
    related_skills: [kanban-worker]
prerequisites:
  commands: [python3]
---

# reasoning-chain

Zero-dependency causal chain recorder for AI agent tool-call decisions. Attach a lightweight trace to every tool call at runtime — recording input context, reasoning, chosen tool+args, and actual outcome — to answer "why did the agent do X?" without logging megabytes of raw transcript.

## When to Use

- Auditing AI agent decisions in regulated environments (financial, medical, legal AI)
- Post-hoc root cause analysis when an agent makes a bad decision
- Building audit trails for agentic workflows
- Tracing multi-step tool-call chains to understand agent behavior

## When NOT to Use

- Real-time agent instrumentation requiring zero latency overhead → use a dedicated agent framework hook
- Full behavioral testing → use a testing framework like AATF spec instead
- Storing large transcript logs → use a dedicated log aggregation system

## Prerequisites

- Python 3.8+ (standard library only — zero pip dependencies)

## Quick Start

```bash
# Initialize a session
reasoning-chain init --session-id abc123 --agent-name claude-code

# Record a tool call
reasoning-chain record \
  --session-id abc123 \
  --tool read_file \
  --input-context "User asked to refactor auth module" \
  --reasoning "Need to understand current structure first" \
  --args '{"path": "/src/auth.py"}' \
  --outcome "success" \
  --output "~140 lines, JWT middleware found"

# Query why an outcome happened
reasoning-chain why --session-id abc123 --outcome "chose to use bcrypt"

# Export as JSON
reasoning-chain export --session-id abc123 --format json

# Render as decision tree
reasoning-chain tree --session-id abc123

# Get causal attribution for a specific tool
reasoning-chain attribute --session-id abc123 --tool write_file

# Register a guard policy
reasoning-chain attach --session-id abc123 --tool write_file --policy require-reasoning
```

## Causal Chain Concept

Each tool-call decision is recorded as an entry with:
- **context** — what triggered the decision (user input, prior output, etc.)
- **reasoning** — the agent's internal reasoning before choosing the tool
- **decision** — the tool name + arguments
- **outcome** — what actually happened
- **output** — the raw return value from the tool

The `why` query walks the chain backward from an outcome to reconstruct the causal path.

## API Reference

### `CausalChainRecorder(session_id, agent_name=None)`

Core recorder class.

```python
from reasoning_chain import CausalChainRecorder

recorder = CausalChainRecorder(session_id="abc123", agent_name="claude-code")

# Record a decision
entry = recorder.record(
    tool="read_file",
    input_context="User asked to refactor auth module",
    reasoning="Need to understand current structure first",
    args={"path": "/src/auth.py"},
    outcome="success",
    output="~140 lines, JWT middleware found",
)

# Query by outcome
results = recorder.why(outcome="chose to use bcrypt")
# Returns entries with a 'because' annotation

# Render as tree
print(recorder.tree())

# Export to JSON
print(recorder.export(format="json"))

# Get attribution for a tool
attrs = recorder.attribute(tool="write_file")

# Attach a policy
policy = recorder.attach(tool="write_file", policy="require-reasoning")

# Access chain directly
print(recorder.chain)

# Clear the chain
recorder.clear()
```

### Module-level functions

```python
from reasoning_chain import init, record, why, export_chain, tree, attribute, attach

recorder = init(session_id="abc123", agent_name="claude-code")
entry = record(session_id="abc123", tool="read_file", input_context="...", reasoning="...", outcome="success")
results = why(session_id="abc123", outcome="chose to use bcrypt")
json_data = export_chain(session_id="abc123", format="json")
tree_output = tree(session_id="abc123")
attrs = attribute(session_id="abc123", tool="write_file")
policy = attach(session_id="abc123", tool="write_file", policy="require-reasoning")
```

## Trace Format Invariants

The causal trace format is defined in `rules/causal-trace.md`. Key invariants:

1. **Index monotonicity** — `entry[i].index == i`
2. **UTC ISO 8601 timestamps**
3. **Non-empty tool names**
4. **Context required at index 0**
5. **Non-empty outcomes**
6. **Backward because-link construction** for causal attribution
7. **Confidence levels** based on chain depth
8. **Session isolation** — each session has an independent chain
9. **Append-only** — entries are never modified after recording

## CLI Commands

| Command | Description |
|---------|-------------|
| `init` | Initialize a session recorder |
| `record` | Record a tool-call decision |
| `why` | Query chain by outcome |
| `export` | Export chain as JSON |
| `tree` | Render as compact decision tree |
| `attribute` | Get causal attribution for a tool |
| `attach` | Register a tool-call guard policy |

## Limitations

- In-memory storage; chain is lost on process exit unless exported
- No built-in persistence (export to JSON for durable storage)
- Designed for single-agent sessions; multi-agent correlations not in scope
- Reasoning text is not validated or parsed — free-form strings only

## Non-Goals

- Not a full behavioral testing framework
- Not an LLM-powered analysis tool
- Not a real-time instrumentation system with zero latency
- Not a distributed tracing system (no multi-process correlation)
