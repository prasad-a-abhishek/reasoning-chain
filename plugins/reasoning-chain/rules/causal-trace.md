# Causal Trace Format and Invariants

> **Purpose:** Define the canonical structure for causal chain trace entries recorded by `CausalChainRecorder`. Every entry in a reasoning chain must satisfy these invariants.

## Entry Schema

```yaml
index:          <integer>     # Monotonically increasing position in the chain
session_id:     <string>      # Session this entry belongs to
agent_name:     <string>     # Optional agent identifier
context:        <string>     # Input context fragment that triggered this decision
reasoning:      <string>     # The agent's reasoning before choosing this tool
tool:           <string>     # The tool that was invoked
args:           <dict>       # Arguments passed to the tool
outcome:        <string>     # Human-readable outcome of the tool call
output:         <string>     # Actual output / return value from the tool
timestamp:      <string>     # ISO 8601 UTC timestamp
because:        <string>     # Computed backward causal link (added by `why()`)
confidence:     <string>     # Computed confidence estimate (added by `attribute()`)
```

## Invariants

### I1 — Index Monotonicity
`entry[i].index == i` for all entries at position `i` in the chain.

### I2 — Timestamps are UTC ISO 8601
All timestamps must be in the form `YYYY-MM-DDTHH:MM:SS.ssssss+00:00` (UTC).

### I3 — Non-empty tool name
`tool` must be a non-empty string. Empty tool names are rejected.

### I4 — Context is required at index 0
The first entry (index 0) must have a non-empty `context` field.

### I5 — Outcome is required
`outcome` must be a non-empty string. Entries with empty outcomes are accepted but flagged as `incomplete`.

### I6 — Because link construction
For entry at index `n`:
- If `n == 0`: `"context[0] {context} → {outcome}"`
- If `n >= 1`: `"because: chain[{max(0, n-2)}], chain[{n-1}] + decision[{n}] → {outcome}"`

### I7 — Confidence levels
- `index == 0` → `"low (no prior context)"`
- `1 <= index <= 2` → `"high (1-2 step causal chain)"`
- `index > 2` → `"medium (multi-step chain)"`

### I8 — Session isolation
Entries from different sessions must not be mixed in a single chain. Each session has an independent chain.

### I9 — Export format
The exported JSON payload must contain:
```json
{
  "session_id": "<id>",
  "agent_name": "<name or null>",
  "chain": [<entry>, ...],
  "metadata": {
    "total_entries": <int>,
    "exported_at": "<timestamp>"
  }
}
```

## Causal Chain Principles

1. **Completeness**: Every tool call must be traceable back to some initial context.
2. **Non-ambiguity**: The `because` link must uniquely identify the causal predecessor(s).
3. **Auditability**: Chain entries are append-only; once recorded, they must not be modified.
4. **Zero-dependency**: The trace format uses only Python standard library types (dict, list, str, int, float, bool, None).
