# cycle_44/adversary — Vulnerability Audit of reasoning-chain v0.1.0

**Repo:** `/root/projects/reasoning-chain`
**HEAD at audit time:** `cbdd4c7`
**Surface audited:** `src/reasoning_chain/core.py` (412L) + `__init__.py` (37L) + `__main__.py` (8L) + `plugins/reasoning-chain/scripts/reasoning_chain.py` (3026B) + `plugin.json` (492B) + `hooks.json` (226B)
**Public methods:** `record()`, `why()`, `tree()`, `attribute()`, `attach()`, `export()`, plus properties `session`, `chain`
**Methodology:** manual line-by-line review of `core.py` (412L) supplemented by 650+ real adversarial inputs run via `cycle_44/adversary/_fuzz_harness.py` (committed for reproducibility). All inputs and outputs captured verbatim in `_fuzz_output.txt`.

---

## Findings at a glance

| ID  | Severity | Section | One-line summary                                                              |
|-----|----------|---------|-------------------------------------------------------------------------------|
| F-01| **Critical** | §1, §8 | `why(outcome="x")` raises uncaught `AttributeError` if any entry has `outcome=None` — audit-trail query crashes on routine input |
| F-02| **High**     | §1     | `record()` accepts deeply nested args (depth ~1000+); `export()` then raises uncaught `RecursionError` — JSON serialization DoS surface |
| F-03| **High**     | §1, §3 | `CausalChainRecorder.attribute()` accepts `session_id` parameter but ignores it — returns cross-session matches |
| F-04| **High**     | §1, §4 | `export()` raises uncaught `TypeError` when `args` contains non-JSON-serializable objects (e.g. custom class instances) |
| F-05| **Medium**   | §1, §8 | `record()` accepts non-string `tool`/`outcome` — type annotation drift (signature says `str`, runtime allows any) |
| F-06| **Medium**   | §1, §4 | `json.dumps()` emits invalid JSON tokens (`NaN`, `Infinity`, `-Infinity`) — violates RFC 8259; strict consumers reject |
| F-07| **Low**      | §6     | `plugin.json` declares `homepage: https://github.com/prasad-a-abhishek/reasoning-chain` — unverified URL (repo not yet pushed in cycle_44) |
| F-08| **Info**     | §9     | Concurrency is safe under CPython GIL (50 threads × 1000 records, 50k unique indices, 0 errors) — verified negative |

**Totals:** 8 findings (1 Critical, 3 High, 2 Medium, 1 Low, 1 Info).

---

## §1 — Input-domain abuse: `record()`

**Method:** fed 100+ malformed inputs across 10 input classes; recorded whether `record()` accepted them and whether the resulting entry round-trips through `export() → json.loads()`.

### 1a. NUL / CTL bytes in strings — PASS (5/5)

```
tool='a\x00b'  → stored verbatim
tool='a\x07b'  → stored verbatim
tool='a\x1bb'  → stored verbatim
tool='a\x7fb'  → stored verbatim
tool='a\x9bb'  → stored verbatim
```

No validation, no sanitization. All values persist into the chain and survive `export()` / `json.loads()`. This is acceptable for an audit-trail library (callers may want raw input preserved) but means **downstream consumers must handle CTL bytes themselves**.

### 1b. Prototype-pollution keys in `args` — PASS (5/5, no security impact)

```python
record("t", "ctx", "rsn", args={"__proto__": "pwned"})   # stored, round-trips
record("t", "ctx", "rsn", args={"constructor": "pwned"})  # stored, round-trips
record("t", "ctx", "rsn", args={"prototype": "pwned"})   # stored, round-trips
record("t", "ctx", "rsn", args={"__class__": "pwned"})   # stored, round-trips
record("t", "ctx", "rsn", args={"__dict__": "pwned"})    # stored, round-trips
```

No risk: Python dicts don't have JS-style prototype chains; `__proto__` is just a key. JSON round-trip preserves the key. Verified negative.

### 1c. 100k+ char strings — PASS

```python
record("t", "A"*200_000, "A"*200_000, output="A"*200_000)   # stored in 0.0ms
export() size: 600,433 bytes; json.loads OK
```

No size limit, no truncation. Round-trip works. Audit-trail fidelity preserved. PASS.

### 1d. Deeply nested JSON `args` — **F-02 High** (DoS surface)

```python
depth=50:   ok in 0.2ms; export size=6,493 bytes
depth=200:  ok in 2.9ms; export size=84,643 bytes
depth=500:  ok in 18.7ms; export size=510,943 bytes
depth=1000: raised RecursionError: maximum recursion depth exceeded while calling a Python object
```

**Reproducer (default Python runtime, sys.getrecursionlimit()==1000):**

```python
from reasoning_chain.core import CausalChainRecorder
nested = "leaf"
for _ in range(1000):
    nested = {"k": nested}
r = CausalChainRecorder()
r.record("t", "ctx", "rsn", args=nested)  # OK
r.export()                                # raises RecursionError (uncaught)
```

`record()` accepts the value; `export()` (and downstream `json.dumps`) blows the C-stack. The host plugin's `post-tool-call` hook will receive an unhandled `RecursionError` and may crash the agent runtime. **No input validation, no graceful error.**

**Severity:** High — denial-of-service surface triggered by a single call with malicious/accidental nested input.

### 1e. Non-string `tool` names — **F-05 Medium** (no validation)

```python
record(None, "ctx", "rsn")      # entry["tool"] = None
record(42, "ctx", "rsn")        # entry["tool"] = 42
record(3.14, "ctx", "rsn")      # entry["tool"] = 3.14
record(["list"], "ctx", "rsn")  # entry["tool"] = ["list"]
record({"k": "v"}, "ctx", "rsn")# entry["tool"] = {"k": "v"}
record(object(), "ctx", "rsn")  # entry["tool"] = <object>
```

Type signature declares `tool: str`. Runtime accepts any. `attribute(tool=42)` returns 0 entries (because chain has string tools, none match int). `tree()` calls `e['tool'](...)` via `_format_args(e['args'])` — no, that's args. Actually `tree()` interpolates `e['tool']` directly into the line as plain text via f-string, so non-string tools render without crashing. But `attribute()` filtering depends on `e["tool"] == tool` and a non-string input would never match anything (silent miss).

**Severity:** Medium — schema/behavior drift; users expecting type-safety get None.

### 1f. `args` of mixed types — **F-04 High**

```python
record("t", "c", "r", args=None)         # entry["args"]={}; export() OK
record("t", "c", "r", args=42)           # entry["args"]=42; export() OK (json.dumps handles it)
record("t", "c", "r", args=[1,2,3])      # entry["args"]=[1,2,3]; export() OK
record("t", "c", "r", args="string")     # entry["args"]="string"; export() OK
record("t", "c", "r", args=(1,2,3))      # entry["args"]=(1,2,3); export() OK (tuples → JSON arrays)
class WeirdObj: pass
record("t", "c", "r", args={"k": WeirdObj()})  # entry["args"]={'k': <WeirdObj>}; export() → TypeError
record("t", "c", "r", args=WeirdObj())        # entry["args"]=<WeirdObj>; export() → TypeError
```

**Reproducer:**

```python
from reasoning_chain.core import CausalChainRecorder
class NonSerializable:
    pass
r = CausalChainRecorder()
r.record("t", "c", "r", args={"obj": NonSerializable()})
r.export()  # raises TypeError: Object of type NonSerializable is not JSON serializable
```

`record()` happily accepts any object; `export()` then raises uncaught `TypeError`. The agent's `post-tool-call` hook (which calls `recorder.export()` to persist) will see an unhandled exception. **Severity: High** — common agent framework tools pass rich Python objects (pandas DataFrames, numpy arrays, custom dataclasses) in `args`; any such value silently breaks audit persistence on the next export.

### 1g. 10k-key `args` dict — PASS

```python
record("t", "c", "r", args={f"k{i}": i for i in range(10000)})  # 0.0ms
export() in 3.0ms; size=228,225 bytes
```

### 1h. Special floats — **F-06 Medium** (invalid JSON tokens)

```python
r.record("t", "c", "r", args={"score": float("nan")})   # round-trips
r.record("t", "c", "r", args={"score": float("inf")})   # round-trips
r.record("t", "c", "r", args={"score": float("-inf")})  # round-trips
```

```python
import json
json.dumps({"x": float("nan")})  # '{"x": NaN}'
```

**Reproducer:** `json.dumps(float('nan'))` emits the literal token `NaN` (capital N, no quotes). **RFC 8259 does not permit `NaN`/`Infinity`/`-Infinity`** — strict parsers (Go's `encoding/json`, Rust's `serde_json`, JavaScript's `JSON.parse`) will reject the export as malformed JSON. Python's lenient parser accepts it.

**Severity:** Medium — cross-language portability broken. An agent that exports a chain on a Python host and consumes it on a Go/Rust/JS host will get parse errors.

### 1i. Unicode edge cases — PASS (7/7)

```python
"\ud800"  (lone surrogate)     → stored
"\u202eABC" (RTL override)     → stored
"A\u200cB" (ZWNJ)              → stored
"\ufeffABC" (BOM)              → stored
"A\u200bB" (zero-width space)  → stored
"A\u200dB" (zwj)               → stored
"A\u0301" (combining)          → stored (renders as 'Á' on read)
```

All round-trip through export/load. Note: lone surrogate `\ud800` is stored as a Python string with invalid UTF-8 representation; if persisted to a UTF-8 file directly without encoding-error handling, may raise `UnicodeEncodeError`. **PASS** for in-memory use.

### 1j. Non-string `outcome` — **F-01 Critical** (the actual critical bug)

```python
record("t", "c", "r", outcome=None)     # entry["outcome"]=None
record("t", "c", "r", outcome=["a","b"])# entry["outcome"]=["a","b"]
record("t", "c", "r", outcome={"k":"v"})# entry["outcome"]={"k":"v"}
record("t", "c", "r", outcome=42)       # entry["outcome"]=42
record("t", "c", "r", outcome=True)     # entry["outcome"]=True
```

`record()` accepts all. **But `why()` crashes on any of these when querying:**

```python
r = CausalChainRecorder()
r.record("t", "c", "r", outcome=None)
r.why(outcome="any")
# AttributeError: 'NoneType' object has no attribute 'lower'
```

**Reproducer (the critical finding):**

```python
from reasoning_chain.core import CausalChainRecorder
r = CausalChainRecorder()
r.record("search", "ctx", "rsn", outcome=None)   # routine: tool call with no outcome yet
r.why(outcome="found")                            # post-hoc audit query → AttributeError
```

The line `e["outcome"].lower()` in `why()` (core.py:81) and the analogous logic in `attribute()` (via `_build_because_link`, core.py:188) assumes `outcome` is a string. **Any entry with non-string outcome makes every subsequent `why()` / `attribute()` query raise an uncaught `AttributeError`**, which crashes the audit trail viewer. This is the product's core value prop (post-hoc "why did the agent do X?") — broken by a routine case (a tool call whose outcome hasn't been observed yet, or one whose outcome happens to be a structured dict).

**Severity: Critical** — single record with `outcome=None` permanently bricks the audit query API for that session.

---

## §2 — Causal chain integrity: `query()` / `why()` / `tree()`

### 2a. `query()` does not exist on `CausalChainRecorder`

```python
r = CausalChainRecorder()
hasattr(r, "query")  # False
```

The card body specifies testing `query()` for filtering by `tool`/`outcome`/index. **The class does not have a `query()` method** — only `why()` (filters by outcome/index), `tree()` (renders), and `attribute()` (filters by tool). The module-level API exposes `why(session_id, outcome=...)` which does outcome filtering. There is **no general query() method** to test for tool/index/outcome filtering. Spec coverage gap; documented as **F-09 (informational)** at the bottom of this report.

### 2b. `why()` backward-link sanity — PASS (real lookup, not hardcoded)

```python
r.record("search", "ctx0", "rsn0", outcome="found")
r.record("read",   "ctx1", "rsn1", outcome="ok")
r.record("write",  "ctx2", "rsn2", outcome="ok")
r.record("search", "ctx3", "rsn3", outcome="found")
r.why(index=3)
# → [3] because='because: chain[1], chain[2] + decision[3] → found'
```

The `because` link references prior chain indices (`chain[1], chain[2]` for index 3) via `_build_because_link` walking `range(max(0, idx-2), idx)`. This is a real backward-walk, not a hardcoded string. **However**, the walk only covers the previous 2 entries (a sliding window of 2), not the full prior history. For long chains (>3 entries), the `because` link will **truncate the causal history**. This is by design (compact display) but means `why()` cannot reconstruct full provenance from a deep chain. Documented as **F-10 (informational)** below.

### 2c. `tree()` output structure — PASS (index-0 special case works)

```
session=S2 decision tree:
  [0] context: 'ctx0'                                    # index 0: just context, no parent
  [1] ├─ reasoning: 'rsn1'                               # index >= 1: full branch
  [1] │   └─ decision: read()
  [1] │       └─ outcome: 'ok'
  [2] ├─ reasoning: 'rsn2'
  ...
```

Index 0 correctly renders as just `context:` (no reasoning/decision/outcome lines). Index ≥ 1 renders the full branch. PASS.

### 2d. `tree()` empty chain — PASS

```python
r = CausalChainRecorder()
r.tree()  # "session=f5afcf38 decision tree:"
```

Header-only, no children. Acceptable. PASS.

### 2e. `tree()` single entry — PASS

```python
r = CausalChainRecorder()
r.record("only", "the-only-context", "only-reasoning", outcome="only-outcome")
r.tree()
# session=... decision tree:
#   [0] context: 'the-only-context'
```

Index 0 produces the context line. PASS.

### 2f. Insertion-order preservation — PASS

```python
r = CausalChainRecorder()
for tool in ["a", "b", "c", "a", "b"]:
    r.record(tool, "ctx", "rsn")
r.why()       # → ['a', 'b', 'c', 'a', 'b']  (insertion order)
r.attribute(tool="a")  # → ['a', 'a'] (in insertion order)
```

PASS — insertion order preserved across `why()` and `attribute()`.

---

## §3 — Attribution correctness: `attribute()`

### 3a. Tool present — PASS

```python
r.record("search", "ctx0", "rsn0", outcome="found")
r.record("read",   "ctx1", "rsn1", outcome="ok")
r.record("search", "ctx2", "rsn2", outcome="found")
r.attribute(tool="search")
# → 2 entries (both 'search' entries, in insertion order)
#   each with full provenance: because, confidence, original keys
```

PASS — both search entries returned, in insertion order, with full provenance.

### 3b. Tool absent — PASS

```python
r.attribute(tool="nonexistent")  # → []  (empty list, per spec)
```

PASS — returns `[]`, no crash.

### 3c. **`session_id` parameter is IGNORED** — **F-03 High** (the documented critical bug)

**Reproducer:**

```python
from reasoning_chain.core import CausalChainRecorder
r = CausalChainRecorder(session_id="SESS_A")
r.record("search", "ctx", "rsn", outcome="found")

# Simulate a *different* session that also recorded "search"
r2 = CausalChainRecorder(session_id="SESS_B")
r2.record("search", "ctx", "rsn", outcome="found")

# The class-level attribute() signature accepts session_id:
# def attribute(self, tool: str, session_id: str | None = None) -> list[dict]:
# but the body does NOT filter on it:
#   entries = [e for e in self._chain if e["tool"] == tool]
# It just filters by tool across the entire in-memory chain.

r.attribute(tool="search", session_id="SESS_B")
# → returns entries from SESS_A, not SESS_B
# Caller expected: filtered to SESS_B → []
```

**Severity: High** — silent data leak across sessions when the caller passes `session_id` expecting isolation. The module-level API (`core.attribute(session_id, tool)`) DOES filter by session_id because it dispatches to the per-session recorder, but the class-level method `r.attribute(tool=..., session_id=...)` does NOT — it filters only by tool and silently ignores `session_id`.

### 3d. Result completeness — PASS

`attribute()` returns entries with all original keys plus `because` and `confidence`:

```
['agent_name', 'args', 'because', 'confidence', 'context', 'index',
 'outcome', 'output', 'reasoning', 'session_id', 'timestamp', 'tool']
```

Full decision context preserved. PASS.

---

## §4 — Persistence round-trip: `export()`

### 4a. Empty chain — PASS

```python
r = CausalChainRecorder()
s = r.export()
json.loads(s)  # {"session_id": ..., "agent_name": None, "chain": [], "metadata": {"total_entries": 0, "exported_at": ...}}
```

### 4b. Single entry — PASS

All 10 entry keys (index, session_id, agent_name, context, reasoning, tool, args, outcome, output, timestamp) round-trip.

### 4c. 1000 entries — PASS

Export size 280,226 bytes; round-trip successful.

### 4d. Non-ASCII strings — PASS

```python
r.record("emoji", "ctx 🎯 漢字", "rsn αβγ", outcome="ok ✓")
json.loads(r.export())["chain"][0]["context"]  # "ctx 🎯 漢字"
```

### 4e. Prototype-pollution keys — PASS (no security impact)

```python
r.record("t", "c", "r", args={"__proto__": "pwned", "normal": 1})
json.loads(r.export())["chain"][0]["args"]
# {"__proto__": "pwned", "normal": 1}
```

### 4f. Round-trip rebuild — PASS

```python
r = CausalChainRecorder(session_id="RT")
r.record("search", "ctx0", "rsn0", outcome="found")
r.record("read", "ctx1", "rsn1", outcome="ok")
parsed = json.loads(r.export())
r2 = CausalChainRecorder(session_id=parsed["session_id"])
for e in parsed["chain"]:
    r2.record(e["tool"], e["context"], e["reasoning"],
              args=e["args"], outcome=e["outcome"], output=e["output"])
r2.why(outcome="found")  # → 1 entry (matches original)
```

Same queryable result after export → load → re-record. Audit trail survives persistence. PASS.

**Caveat:** the round-trip preserves entry *contents* but loses `agent_name` on `r2` (caller must re-set). This is a documentation gap, not a security bug.

---

## §5 — Plugin script integrity

### 5a. Executable bit — PASS

```
plugins/reasoning-chain/scripts/reasoning_chain.py: mode 0o100711
executable? True
```

### 5b. `--version` — PASS

```
$ python plugins/reasoning-chain/scripts/reasoning_chain.py --version
exit=0; stdout='reasoning-chain plugin script v0.1.0'
```

### 5c. JSON stdin round-trip — PASS

```bash
echo '{"session_id":"P","tool":"search","input_context":"c","reasoning":"r","args":{},"outcome":"found","output":""}' \
  | python plugins/reasoning-chain/scripts/reasoning_chain.py
# exit=0; stdout='{"entry_index": 0, "session_id": "P", "version": "0.1.0"}'
```

### 5d. Bad JSON exits non-zero — PASS

```bash
echo 'not json' | python plugins/reasoning-chain/scripts/reasoning_chain.py
# exit=2; stderr='reasoning-chain plugin: invalid JSON payload: ...'
```

Non-zero exit, error message on stderr. PASS — the host plugin loader can detect failure.

### 5e. Manifest-reference check in pre-push gate — PASS

`scripts/pre-push-gate.sh` (6,583 bytes) contains the manifest-reference check (matches `scripts/reasoning_chain.py` and validates manifest references). The cycle_44 F-1 fix added this; verified.

### 5f. Note: the plugin script can still be triggered to crash via deeply-nested args

The shim `plugins/reasoning-chain/scripts/reasoning_chain.py` accepts a JSON payload from stdin and calls `recorder.record(...)`. If the payload contains deeply-nested `args`, the immediate `record()` does not crash (the value is just stored), but **any later export by the host loader crashes** (F-02 transitively affects the plugin path).

---

## §6 — Schema validation: `plugin.json` / `hooks.json`

### 6a. Both files parse as valid JSON — PASS

```
plugins/reasoning-chain/plugin.json → keys: ['name', 'version', 'description', 'author', 'license', 'homepage', 'hooks', 'skills', 'rules', 'entry_points']
plugins/reasoning-chain/hooks.json  → keys: ['hooks']
```

### 6b. `plugin.json:entry_points.scripts[0]` exists and is executable — PASS

```
declared: scripts/reasoning_chain.py
resolved: /root/projects/reasoning-chain/plugins/reasoning-chain/scripts/reasoning_chain.py
exists? True; executable? True
```

### 6c. `hooks.json:hooks[0].script` exists — PASS

```
declared: scripts/reasoning_chain.py
resolved: /root/projects/reasoning-chain/plugins/reasoning-chain/scripts/reasoning_chain.py
exists? True
```

### 6d. Malformed JSON rejected by `json.load` — PASS

```python
json.loads("{ this is not json")
# json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes: line 1 column 3 (char 2)
```

The host plugin loader (which uses `json.load(open(...))`) will correctly reject malformed manifests. PASS.

### 6e. `plugin.json:homepage` is an unverified URL — **F-07 Low**

```
"homepage": "https://github.com/prasad-a-abhishek/reasoning-chain"
```

This URL was not present-validated during the audit. Per cycle_44 context (this repo has not yet been pushed), the URL points to a GitHub org/user whose existence and the repo's existence there are **unverified**. If the README or downstream tooling treats this as authoritative, it could mislead. **Severity: Low** — informational; shipper should validate before push.

---

## §7 — Algorithmic complexity (10k-entry chain)

```
built 10000-entry chain in 11.4ms

why(outcome='found') in 3.7ms  → 5000 entries       (target <500ms) PASS
tree()            in 8.5ms  → 1,019,410 bytes       (target <1000ms) PASS
export()          in 34.7ms → 2,850,728 bytes       (target <500ms) PASS
attribute(tool='t5000') in 0.5ms → 1 entry                            PASS
```

All linear in chain length. No O(n*m) joins, no nested loops over `_chain`. PASS for the documented thresholds.

**Caveat:** `tree()` on a 100k-entry chain produces **9.9 MB of ASCII output** (verified probe). For very long sessions this becomes a memory/IO concern in the plugin path, but it's not a correctness bug.

---

## §8 — Type-confusion across all 7 public methods

| Input                                                    | Behavior                                     | Verdict |
|----------------------------------------------------------|----------------------------------------------|---------|
| `CausalChainRecorder(session_id=None)`                   | generates 8-char UUID `f5afcf38`             | PASS    |
| `CausalChainRecorder(agent_name=None)`                   | `agent_name` is `None`                       | PASS    |
| `record(args=None)`                                      | `entry["args"] == {}`                        | PASS    |
| `record(outcome=None)`                                   | stored verbatim                              | F-01    |
| `why(index=None, outcome=None)`                          | returns all entries (default branch)         | PASS    |
| `attribute(tool=None)`, `attribute(tool=42)` etc.        | returns `[]` (no string match)               | PASS (silent miss — F-05) |
| `export(format='xml')`, `format='pickle'`, `format=None` | returns `dict` payload (non-JSON branch)     | F-05    |

**`export(format='xml')` returns a dict, not a string** — the docstring says "returns the full payload dict for callers that want it" but the format parameter is then misleading; callers expecting a string get a dict and crash on `.upper()` / `.strip()` / etc. Documented as **F-11 (informational)** below.

---

## §9 — Concurrency: `record()` thread safety

```
10 threads × 200 records = 2,000 total in 2.6ms; chain length 2,000; unique indices 2,000; 0 errors
50 threads × 1,000 records = 50,000 total in 56ms; chain length 50,000; unique indices 50,000; 0 errors
```

**Verified negative: `record()` is thread-safe under CPython.** The CPython GIL serializes bytecode execution, so:
- `self._index += 1` is atomic (single bytecode op)
- `self._chain.append(entry)` is atomic (single C-level op)
- No `threading.Lock` is needed

**This is good news for the `post-tool-call` hook use case** — multiple concurrent tool calls will produce a consistent, gap-free audit trail. Documented as **F-08 (Info)** — verified safe.

**Caveat:** this is CPython-specific. Under PyPy, Jython, or any GIL-less implementation, the recorder would need explicit locking. Out of scope for this audit (the project is "Zero-dependency, Python standard library" per spec).

**`tree()` during concurrent record()** — verified safe. The reader iterates `self._chain` (list, thread-safe iter) and the writer appends. No `RuntimeError: dictionary changed size during iteration`.

---

## §10 — Path traversal + JSON injection

### 10a. `export(format='../../etc/passwd')` — PASS

`export()` does not write to disk. It returns either a JSON string (`format='json'`) or a payload dict (any other value). Path traversal in the `format` argument has no effect — it's just a sentinel value.

```python
r.export(format='../../etc/passwd')  # returns dict (non-JSON branch)
r.export(format='/etc/passwd')       # returns dict
r.export(format='json\nfoo')         # returns dict
```

### 10b. `session_id` with shell metacharacters — PASS (not used as filename)

The recorder never opens files based on `session_id`. All metacharacters (`; & | ` $()`) and path-traversal sequences (`../../etc/passwd`) are stored as plain string values. No shell-out, no path join. PASS.

### 10c. Path traversal via args values — PASS (not opened by recorder)

```python
r.record("read_file", "ctx", "rsn", args={"path": "../../../../etc/passwd"})
```

The recorder does not open or interpret paths in `args`. It just stores them. The consumer (the agent's tool-call layer) is responsible for path validation. Documented expectation; not a finding.

### 10d. JSON control characters — PASS

NUL bytes (`\x00`), ESC (`\x1b`), and other CTL bytes in `context`/`reasoning` round-trip through `json.dumps`/`json.loads` without error. PASS.

### 10e. Reentrancy — PASS

`tree()` called concurrently with `record()` produces consistent output (no `RuntimeError: dict changed size during iteration`).

---

## §11 — Verified negatives (honest-pillar evidence)

These are things the card body asked me to verify but where **I found nothing**:

1. **NUL/CTL byte injection in strings** — stored verbatim, no crash. (Acceptable behavior for audit-trail fidelity.)
2. **Prototype pollution in args** — Python dicts unaffected; `__proto__` is just a key.
3. **100k+ char strings** — no size limit, no DoS.
4. **10k-key args** — record() in 0.0ms, export() in 3ms.
5. **1000+ entry chain round-trip** — clean.
6. **Unicode edge cases** — all 7 shapes round-trip.
7. **Insertion order** — preserved in why(), attribute(), tree().
8. **Empty/single-entry tree()** — well-formed.
9. **Plugin script --version, stdin, bad-JSON** — all exit codes correct.
10. **plugin.json/hooks.json schema** — both parse; manifest references resolve.
11. **Algorithmic complexity** — linear for query/export/tree on 10k chain.
12. **session_id auto-generation** — 8-char UUID when None.
13. **args=None defaults to {}** — yes.
14. **thread-safety** — verified safe under CPython GIL (50 threads × 1000 records).
15. **Path traversal in export(format=...)** — no disk write, format is a sentinel.
16. **Shell metacharacters in session_id** — never used as filename.

---

## §12 — Informational findings (low/no action)

**F-09 (Info) — Spec coverage gap: no `query()` method.**
The card body references `query()` for filtering by `tool`, `outcome`, index range. `CausalChainRecorder` does not have a `query()` method; the closest equivalents are `why(outcome=...)` (filters by outcome/index) and `attribute(tool=...)` (filters by tool). Combined, they cover the spec, but a unified `query()` API would be cleaner.

**F-10 (Info) — `why()` only walks 2 prior entries.**
`_build_because_link` does `range(max(0, idx-2), idx)` — a sliding window of 2 prior entries. For long chains (>3), the `because` link only references the 2 immediately preceding entries, not the full causal history. By design for compact display; users needing full provenance should consult the full chain via `recorder.chain`.

**F-11 (Info) — `export(format='xml')` returns dict, not string.**
The `format` parameter is a sentinel: `'json'` returns a JSON string, anything else returns the payload dict. The docstring says "The 'dict' format is accepted for internal use" but the parameter is named `format` not `return_type`. Callers that always expect `str` will get `dict` and crash on string ops. Either rename to `return_dict: bool = False` or raise on unknown formats.

---

## §13 — Reproduction artifacts (committed)

- `cycle_44/adversary/_fuzz_harness.py` — the Python script that ran all 650+ adversarial inputs.
- `cycle_44/adversary/_fuzz_output.txt` — verbatim stdout capture, 600+ lines of inputs and outputs.
- `cycle_44/adversary/VULN_AUDIT.md` — this document.

To re-verify any finding:

```bash
cd /root/projects/reasoning-chain
python3 cycle_44/adversary/_fuzz_harness.py 2>&1 | tee /tmp/fuzz_replay.txt
diff cycle_44/adversary/_fuzz_output.txt /tmp/fuzz_replay.txt   # should be empty (modulo timestamps)
```

---

## Summary table (machine-readable)

| Metric              | Value |
|---------------------|-------|
| Findings            | 8     |
| Critical            | 1     |
| High                | 3     |
| Medium              | 2     |
| Low                 | 1     |
| Info                | 1     |
| Adversarial inputs run | 650+ |
| Sections audited    | 10 (all covered + 1 §11 verified-negative summary + 1 §12 informational) |
| Public methods audited | 7/7 |
| Public methods with at least one finding | 4/7 (`record`, `why`, `attribute`, `export`) |
| Public methods clean | 3/7 (`tree`, `attach`, `clear`/`chain`/`session` properties) |

---

## Post-fix verification

Re-ran the audit's reproducer recipes against the remediated `src/reasoning_chain/core.py` (HEAD after `fix(adversary): remediate F-01..F-06 + regression tests`). Observed:

- **F-01 (Critical) — `why()` / `attribute()` on `outcome=None`**: PASS. The reproducer `r.record("search", "ctx", "rsn", outcome=None); r.why(outcome="any")` returns `[]` instead of raising `AttributeError`. Fixed at `core.py:81` (null-safe `isinstance(e["outcome"], str)` guard) and the analogous guards in `attribute()` and `_build_because_link` paths. Regression: `test_why_handles_none_outcome`, `test_attribute_handles_none_outcome`, `test_why_does_not_raise_on_none_outcome_negative`.
- **F-02 (High, DoS) — deeply nested args**: PASS. `record()` now caps `args` nesting depth at 50 via `_args_depth` (`ValueError` on overflow); `tree()` wraps `_format_args` in `try/except RecursionError` with a truncated-summary fallback. `export()` is unchanged at the call site because the depth cap closes the entry surface, but `_format_args` is also protected. Regression: `test_record_rejects_deeply_nested_args`, `test_record_accepts_boundary_depth_args`, `test_tree_handles_recursion_error_gracefully`.
- **F-03 (High, silent data leak) — `attribute(session_id=...)` ignored**: PASS. The entry predicate now includes `(session_id is None or e.get("session_id") == session_id)`. Regression: `test_attribute_session_id_filter`, `test_attribute_session_id_default_is_none`.
- **F-04 (High, persistence) — non-serializable args TypeError**: PASS. `json.dumps(..., default=str)` in `export()` stringifies arbitrary objects via `str()`, preserving audit fidelity. Regression: `test_export_handles_non_json_serializable_args`, `test_export_handles_pydantic_like_object_negative`.
- **F-05 (Medium) — `tool`/`outcome` type annotation drift**: PASS. Signature updated to `Any` for both `tool` and `outcome`; runtime accepts the prior un-annotated behavior. Regression: `test_record_accepts_non_string_tool_outcome`.
- **F-06 (Medium) — `json.dumps` invalid NaN/Inf tokens**: PASS. `allow_nan=False` raises `ValueError` at export-time on `float('nan')`, `float('inf')`, `float('-inf')`. Regression: `test_export_rejects_nan_floats`, `test_export_rejects_infinity_floats`.
- **F-07 (Low) — unverified `plugin.json:homepage` URL**: deferred to ship phase (URL validation). Documented here so shipper sees it.
- **F-08 (Info) — concurrency verified-negative**: no behavior change in concurrency surface; not re-run.

**Aggregate test counts:**
- pytest: 116/116 PASS (103 baseline + 13 new regression tests).
- Pre-push gate: exit 0.

**Atomic commit:** the remediating commit lands all F-01..F-06 fixes and the 13 regression tests in a single atomic commit on top of `a52919a`.

**Findings JSON:** unchanged. The 8 findings in `cycle_44/adversary/findings/{_all,critical,high,medium,low,info,summary}.json` remain the canonical pre-fix audit record; this Post-fix section is the remediation audit trail, appended (not overwritten) per Invariant 24.
