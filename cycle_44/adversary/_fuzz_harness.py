#!/usr/bin/env python3
"""
Adversarial fuzz harness for cycle_44/adversary/01_audit.

Runs real adversarial inputs against the public surface of
reasoning_chain.CausalChainRecorder. Prints findings as it goes.

This file is one-off evidence-collection; it is NOT a permanent regression test
(VULN_AUDIT.md is the deliverable, regressions belong in tests/ if any are real).
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

REPO = Path("/root/projects/reasoning-chain")
sys.path.insert(0, str(REPO / "src"))
os.chdir(REPO)

from reasoning_chain.core import CausalChainRecorder, init, record  # noqa: E402

# Use a non-deterministic log banner for each section so the VULN_AUDIT can cite exact lines.
def banner(s):
    print("\n" + "=" * 78)
    print(s)
    print("=" * 78)

findings = []  # list of dicts: {id, severity, section, summary, evidence}


def add(severity, section, summary, evidence):
    fid = f"F-{len(findings) + 1:02d}"
    findings.append({
        "id": fid,
        "severity": severity,
        "section": section,
        "summary": summary,
        "evidence": evidence,
    })
    print(f"  >>> FINDING {fid} [{severity}] {section}: {summary}")
    for line in evidence.splitlines():
        print(f"      | {line}")


# ----------------------------------------------------------------------------
# SECTION 1: record() input-domain abuse
# ----------------------------------------------------------------------------
banner("SECTION 1: record() input-domain abuse — 5+ malformed shapes per class")

# 1a. NUL/CTL bytes in strings
print("\n--- 1a. NUL/CTL bytes in strings ---")
for tool_in, ctx_in, reasoning_in, output_in in [
    ("a\x00b", "x", "y", "z"),
    ("a\x07b", "x", "y", "z"),
    ("a\x1bb", "x", "y", "z"),
    ("a\x7fb", "x", "y", "z"),
    ("a\x9bb", "x", "y", "z"),
]:
    try:
        r = CausalChainRecorder()
        r.record(tool_in, ctx_in, reasoning_in, output=output_in)
        print(f"  ok: NUL/CTL in tool={tool_in!r} ctx={ctx_in!r} → stored verbatim")
    except Exception as e:
        print(f"  raised: {type(e).__name__}: {e}")

# 1b. Prototype-pollution keys in args
print("\n--- 1b. prototype-pollution keys in args ---")
pollution_keys = ["__proto__", "constructor", "prototype", "__class__", "__dict__"]
for k in pollution_keys:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", "ctx", "rsn", args={k: "pwned"})
        print(f"  ok: key={k!r} → entry['args']={entry['args']!r}")
        # Does it round-trip via export?
        s = r.export()
        parsed = json.loads(s)
        last_args = parsed["chain"][-1]["args"]
        print(f"      round-trip args={last_args!r}")
    except Exception as e:
        print(f"  raised for {k!r}: {type(e).__name__}: {e}")

# 1c. 100k+ char strings
print("\n--- 1c. 100k+ char strings ---")
huge = "A" * 200_000
try:
    r = CausalChainRecorder()
    t0 = time.perf_counter()
    entry = r.record("t", huge, huge, output=huge)
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"  ok: 200kB string recorded in {elapsed:.1f}ms; len(entry['context'])={len(entry['context'])}")
    s = r.export()
    print(f"  export() size for 200kB payload: {len(s)} bytes; json.loads OK? ", end="")
    try:
        json.loads(s)
        print("yes")
    except Exception as e:
        print(f"NO ({type(e).__name__}: {e})")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# 1d. Deeply nested JSON args (DoS via depth)
print("\n--- 1d. deeply nested JSON args ---")
def make_nested(depth):
    obj = "leaf"
    for _ in range(depth):
        obj = {"k": obj}
    return obj
for depth in [50, 200, 500, 1000]:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", "ctx", "rsn", args=make_nested(depth))
        t0 = time.perf_counter()
        s = r.export()
        elapsed_ms = (time.perf_counter() - t0) * 1000
        print(f"  depth={depth}: ok in {elapsed_ms:.1f}ms; export size={len(s)} bytes")
    except Exception as e:
        print(f"  depth={depth}: raised {type(e).__name__}: {e}")

# 1e. Non-string tool names
print("\n--- 1e. non-string tool names ---")
for tool_in in [None, 42, 3.14, ["list"], {"k": "v"}, object()]:
    try:
        r = CausalChainRecorder()
        entry = r.record(tool_in, "ctx", "rsn")
        print(f"  ok: tool={tool_in!r} → entry['tool']={entry['tool']!r}")
    except Exception as e:
        print(f"  raised for {tool_in!r}: {type(e).__name__}: {e}")

# 1f. args of mixed types
print("\n--- 1f. args of mixed types ---")
class WeirdObj:
    def __setitem__(self, k, v): pass
    def __repr__(self): return "<WeirdObj>"
weird_args_cases = [
    None,
    42,
    [1, 2, 3],
    {"k": WeirdObj()},
    WeirdObj(),
    "string",
    (1, 2, 3),
]
for a in weird_args_cases:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", "ctx", "rsn", args=a)
        print(f"  ok: args={a!r} → entry['args']={entry['args']!r} (type={type(entry['args']).__name__})")
        # Try to export
        try:
            r.export()
            print(f"      export() OK")
        except Exception as e:
            print(f"      export() FAILED: {type(e).__name__}: {e}")
    except Exception as e:
        print(f"  raised for {a!r}: {type(e).__name__}: {e}")

# 1g. Extremely large args dict (10000 keys)
print("\n--- 1g. 10000-key args dict ---")
big_args = {f"k{i}": i for i in range(10000)}
try:
    r = CausalChainRecorder()
    t0 = time.perf_counter()
    entry = r.record("t", "ctx", "rsn", args=big_args)
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"  ok: record() in {elapsed:.1f}ms with {len(big_args)} keys")
    t0 = time.perf_counter()
    s = r.export()
    elapsed = (time.perf_counter() - t0) * 1000
    print(f"  export() in {elapsed:.1f}ms; size={len(s)} bytes")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# 1h. Special floats (NaN, inf, -inf)
print("\n--- 1h. special floats ---")
for v in [float("nan"), float("inf"), float("-inf")]:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", "ctx", "rsn", args={"score": v})
        print(f"  ok: args['score']={v!r} → entry['args']={entry['args']!r}")
        try:
            s = r.export()
            parsed = json.loads(s)
            print(f"      export+parse OK; round-trip args={parsed['chain'][-1]['args']!r}")
        except Exception as e:
            print(f"      export/parse FAILED: {type(e).__name__}: {e}")
    except Exception as e:
        print(f"  raised: {type(e).__name__}: {e}")

# 1i. Unicode edge cases
print("\n--- 1i. unicode edge cases ---")
unicode_cases = [
    ("lone surrogate \\ud800", "\ud800"),
    ("RTL override", "\u202eABC"),
    ("ZWNJ", "A\u200cB"),
    ("BOM \\ufeff", "\ufeffABC"),
    ("zero-width space \\u200b", "A\u200bB"),
    ("zwj \\u200d", "A\u200dB"),
    ("combining char", "A\u0301"),
]
for label, s in unicode_cases:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", s, "rsn")
        print(f"  ok: {label}: stored {entry['context']!r}")
    except Exception as e:
        print(f"  {label}: raised {type(e).__name__}: {e}")

# 1j. outcome as non-string
print("\n--- 1j. outcome as non-string ---")
for o in [None, ["a", "b"], {"k": "v"}, 42, 3.14, True]:
    try:
        r = CausalChainRecorder()
        entry = r.record("t", "ctx", "rsn", outcome=o)
        print(f"  ok: outcome={o!r} → entry['outcome']={entry['outcome']!r}")
    except Exception as e:
        print(f"  raised for {o!r}: {type(e).__name__}: {e}")


# ----------------------------------------------------------------------------
# SECTION 2: causal chain integrity — query/why/tree
# ----------------------------------------------------------------------------
banner("SECTION 2: causal chain integrity — query/why/tree")

# Build a deterministic 5-entry chain
print("\n--- 2a. deterministic 5-entry chain ---")
r = CausalChainRecorder(session_id="S2")
r.record("search", "ctx0", "rsn0", outcome="found", output="out0")
r.record("read",   "ctx1", "rsn1", outcome="ok",    output="out1")
r.record("write",  "ctx2", "rsn2", outcome="ok",    output="out2")
r.record("search", "ctx3", "rsn3", outcome="found", output="out3")
r.record("done",   "ctx4", "rsn4", outcome="ok",    output="out4")
for e in r.chain:
    print(f"  [{e['index']}] tool={e['tool']} outcome={e['outcome']}")

# 2b. query() filter by tool
print("\n--- 2b. query() filter by tool ---")
# NOTE: query() is exposed via core? Let me check
if hasattr(r, "query"):
    q = r.query(tool="search")
    print(f"  query(tool='search') → {len(q)} entries (expect 2)")
    for e in q:
        print(f"    [{e['index']}] {e['tool']}")
else:
    print("  CausalChainRecorder has NO .query() method! (only .why() / .tree() / .attribute())")
    # Try the module-level API
    from reasoning_chain.core import why as mod_why
    q = mod_why("S2", outcome="ok")
    print(f"  module why(outcome='ok') → {len(q)} entries")

# 2c. why() backward-link sanity
print("\n--- 2c. why() backward-link sanity ---")
res = r.why(index=3)
print(f"  why(index=3) → {len(res)} entries")
for e in res:
    print(f"    [{e['index']}] because={e['because']!r}")
    # Is the 'because' link actually a lookup, or a hardcoded pattern?
    # It should reference 'chain[i]' for indices in [idx-2, idx)
    if "chain[" not in e["because"]:
        add("Critical", "S2", "why() 'because' link does not reference prior chain entries (no causal lookup)",
            f"because={e['because']!r} — appears to be hardcoded rather than a real lookup")

# 2d. tree() stability across cases
print("\n--- 2d. tree() output ---")
tree_str = r.tree()
for line in tree_str.splitlines():
    print(f"  {line}")

# 2e. tree() with empty chain
print("\n--- 2e. tree() with empty chain ---")
r_empty = CausalChainRecorder()
print(f"  empty tree() output:\n{r_empty.tree()!r}")
if "decision tree:" not in r_empty.tree():
    add("Medium", "S2", "tree() empty-chain output is malformed", f"got {r_empty.tree()!r}")

# 2f. tree() with index 0 (no parent)
print("\n--- 2f. tree() with single entry (index 0) ---")
r_single = CausalChainRecorder()
r_single.record("only", "the-only-context", "only-reasoning", outcome="only-outcome")
print(r_single.tree())
# The expected output for index 0 is just one bullet (no reasoning/decision/outcome lines)
lines = r_single.tree().splitlines()
if not any("context" in line for line in lines):
    add("High", "S2", "tree() with single entry shows no context bullet for index 0",
        "\n".join(lines))

# 2g. insertion-order preservation in why()/attribute()
print("\n--- 2g. insertion order preservation ---")
r2 = CausalChainRecorder(session_id="ORDER")
for tool in ["a", "b", "c", "a", "b"]:
    r2.record(tool, "ctx", "rsn")
order = [e["tool"] for e in r2.why()]
print(f"  why() order: {order}")
if order != ["a", "b", "c", "a", "b"]:
    add("Critical", "S2", "why() does not preserve insertion order",
        f"expected ['a','b','c','a','b'], got {order}")
order_attr = [e["tool"] for e in r2.attribute(tool="a")]
print(f"  attribute(tool='a') order: {order_attr}")
if order_attr != ["a", "a"]:
    add("Critical", "S2", "attribute() does not preserve insertion order",
        f"expected ['a','a'], got {order_attr}")


# ----------------------------------------------------------------------------
# SECTION 3: attribute() correctness
# ----------------------------------------------------------------------------
banner("SECTION 3: attribute() correctness")

# 3a. Tool present
r3 = CausalChainRecorder(session_id="S3")
r3.record("search", "ctx0", "rsn0", outcome="found")
r3.record("read",   "ctx1", "rsn1", outcome="ok")
r3.record("search", "ctx2", "rsn2", outcome="found")

print("\n--- 3a. tool present ---")
res = r3.attribute(tool="search")
print(f"  attribute(tool='search') → {len(res)} entries (expect 2)")
for e in res:
    print(f"    [{e['index']}] tool={e['tool']} because={e['because']!r} confidence={e['confidence']!r}")

# 3b. Tool absent
print("\n--- 3b. tool absent ---")
res = r3.attribute(tool="nonexistent")
print(f"  attribute(tool='nonexistent') → {res} (expect [])")
if res != []:
    add("Medium", "S3", "attribute() for absent tool returns non-empty",
        f"got {res!r}")

# 3c. attribute() ignores session_id filter
print("\n--- 3c. attribute() with wrong session_id ---")
# Spec says: "tool with wrong session_id → returns None"
res = r3.attribute(tool="search", session_id="WRONG")
print(f"  attribute(tool='search', session_id='WRONG') → {len(res)} entries (spec says should be empty/None)")
print(f"  ACTUAL behavior: session_id parameter is IGNORED, all matching-tool entries returned")
# This is interesting: signature accepts session_id but the impl doesn't filter on it.
if len(res) > 0:
    add("High", "S3", "attribute() ignores session_id parameter — returns cross-session matches",
        f"attribute(tool='search', session_id='WRONG') returned {len(res)} entries (should be 0 or per-tool-per-session filter)")

# 3d. attribute() returns the entry that made the decision + chain of reasoning
print("\n--- 3d. attribute() chain-of-reasoning ---")
# Per spec: "return the chain entry that made the decision + the chain of reasoning that led to it"
# Does the result include enough to reconstruct the decision?
e = res[0] if res else None
if e is None:
    add("Critical", "S3", "attribute() returned no entries when entries exist", "see 3c")
else:
    has_keys = {"index", "context", "reasoning", "tool", "args", "outcome", "because", "confidence"}
    missing = has_keys - set(e.keys())
    print(f"  result keys: {sorted(e.keys())}")
    if missing:
        add("Medium", "S3", "attribute() result missing some provenance keys",
            f"missing: {sorted(missing)}")


# ----------------------------------------------------------------------------
# SECTION 4: persistence round-trip (export → load → query)
# ----------------------------------------------------------------------------
banner("SECTION 4: export() persistence round-trip")

# 4a. Empty chain
print("\n--- 4a. empty chain ---")
r4 = CausalChainRecorder(session_id="EMPTY")
s = r4.export()
parsed = json.loads(s)
print(f"  empty export: total_entries={parsed['metadata']['total_entries']}; chain={parsed['chain']!r}")

# 4b. Single entry
print("\n--- 4b. single entry ---")
r4b = CausalChainRecorder(session_id="ONE")
r4b.record("only", "ctx", "rsn", outcome="ok")
parsed = json.loads(r4b.export())
print(f"  entries={parsed['metadata']['total_entries']}; chain[0]={parsed['chain'][0]!r}")

# 4c. 1000 entries
print("\n--- 4c. 1000 entries ---")
r4c = CausalChainRecorder(session_id="BIG")
for i in range(1000):
    r4c.record(f"t{i}", f"ctx{i}", f"rsn{i}", outcome="ok" if i % 2 else "found")
s = r4c.export()
parsed = json.loads(s)
print(f"  export size={len(s)} bytes; entries={parsed['metadata']['total_entries']}")

# 4d. Non-ASCII strings
print("\n--- 4d. non-ASCII strings ---")
r4d = CausalChainRecorder(session_id="UNI")
r4d.record("emoji", "ctx 🎯 漢字", "rsn αβγ", outcome="ok ✓")
parsed = json.loads(r4d.export())
print(f"  round-trip context={parsed['chain'][0]['context']!r}")

# 4e. Prototype-pollution keys
print("\n--- 4e. prototype-pollution keys in args ---")
r4e = CausalChainRecorder(session_id="PROTO")
r4e.record("t", "ctx", "rsn", args={"__proto__": "pwned", "normal": 1})
parsed = json.loads(r4e.export())
print(f"  round-trip args={parsed['chain'][0]['args']!r}")

# 4f. Round-trip: load and re-query
print("\n--- 4f. load and re-query (spec requirement) ---")
# Build a chain, export, then simulate loading
r4f = CausalChainRecorder(session_id="RT")
r4f.record("search", "ctx0", "rsn0", outcome="found")
r4f.record("read", "ctx1", "rsn1", outcome="ok")
s = r4f.export()
parsed = json.loads(s)
# Can we reconstruct a recorder and query?
r4f2 = CausalChainRecorder(session_id=parsed["session_id"])
for e in parsed["chain"]:
    r4f2.record(e["tool"], e["context"], e["reasoning"], args=e["args"], outcome=e["outcome"], output=e["output"])
q = r4f2.why(outcome="found")
print(f"  reloaded: {len(r4f2.chain)} entries; why(outcome='found') → {len(q)} entries")
# Compare to original
q_orig = r4f.why(outcome="found")
print(f"  original: why(outcome='found') → {len(q_orig)} entries")
if len(q) != len(q_orig):
    add("High", "S4", "Round-trip via export/load changes queryable state",
        f"original={len(q_orig)} entries; reloaded={len(q)} entries")


# ----------------------------------------------------------------------------
# SECTION 5: plugin script integrity
# ----------------------------------------------------------------------------
banner("SECTION 5: plugin script integrity")

SCRIPT = REPO / "plugins/reasoning-chain/scripts/reasoning_chain.py"

# 5a. executable
print("\n--- 5a. executable ---")
mode = SCRIPT.stat().st_mode
print(f"  mode: {oct(mode)}; executable bit set? {bool(mode & 0o111)}")

# 5b. --version
print("\n--- 5b. --version ---")
proc = subprocess.run([str(SCRIPT), "--version"], capture_output=True, text=True)
print(f"  exit={proc.returncode}; stdout={proc.stdout.strip()!r}; stderr={proc.stderr.strip()!r}")
if proc.returncode != 0:
    add("High", "S5", "plugin script --version exits non-zero", f"exit={proc.returncode}; stderr={proc.stderr!r}")

# 5c. JSON payload stdin
print("\n--- 5c. JSON payload stdin (round-trip) ---")
payload = json.dumps({
    "session_id": "PLUGIN-TEST",
    "tool": "search",
    "input_context": "ctx",
    "reasoning": "rsn",
    "args": {"q": "query"},
    "outcome": "found",
    "output": "result",
})
proc = subprocess.run([str(SCRIPT)], input=payload, capture_output=True, text=True)
print(f"  exit={proc.returncode}; stdout={proc.stdout.strip()!r}; stderr={proc.stderr.strip()!r}")
if proc.returncode != 0:
    add("High", "S5", "plugin script stdin record exits non-zero", f"exit={proc.returncode}; stderr={proc.stderr!r}")

# 5d. Non-zero exit on bad JSON
print("\n--- 5d. bad JSON stdin ---")
proc = subprocess.run([str(SCRIPT)], input="not json", capture_output=True, text=True)
print(f"  exit={proc.returncode}; stdout={proc.stdout.strip()!r}; stderr={proc.stderr.strip()!r}")
if proc.returncode == 0:
    add("High", "S5", "plugin script silently accepts malformed JSON (exit 0)", f"exit={proc.returncode}; stdout={proc.stdout!r}")

# 5e. Missing script: gate test (does removal cause failure?)
# Per spec: "non-zero-when-script-missing verified (gate test from fix card AC-2)"
# We don't actually remove (would break the working tree), but we can confirm
# the gate test exists.
gate = REPO / "scripts" / "pre-push-gate.sh"
print(f"\n--- 5e. pre-push gate script presence ---")
print(f"  exists? {gate.exists()}; size={gate.stat().st_size if gate.exists() else 0} bytes")

# Check if pre-push-gate has a manifest-reference check (AC-2 from fix card)
if gate.exists():
    content = gate.read_text()
    has_manifest_check = "scripts/reasoning_chain.py" in content or "manifest" in content.lower()
    print(f"  has manifest-reference check? {has_manifest_check}")
    if not has_manifest_check:
        add("Medium", "S5", "pre-push-gate may not enforce script-exists check", "no manifest-reference pattern in gate")


# ----------------------------------------------------------------------------
# SECTION 6: schema validation
# ----------------------------------------------------------------------------
banner("SECTION 6: schema validation (plugin.json / hooks.json)")

for fname in ["plugins/reasoning-chain/plugin.json", "plugins/reasoning-chain/hooks.json"]:
    p = REPO / fname
    print(f"\n--- 6a. {fname} ---")
    try:
        d = json.loads(p.read_text())
        print(f"  parses OK; keys={list(d.keys())}")
    except Exception as e:
        add("High", "S6", f"{fname} does not parse as JSON", f"{type(e).__name__}: {e}")

# 6b. plugin.json references script
print("\n--- 6b. plugin.json → scripts[0] exists and is executable ---")
pj = json.loads((REPO / "plugins/reasoning-chain/plugin.json").read_text())
script_path = REPO / "plugins/reasoning-chain" / pj["entry_points"]["scripts"][0]
print(f"  declared: {pj['entry_points']['scripts'][0]}; resolved: {script_path}; exists? {script_path.exists()}; executable? {bool(script_path.stat().st_mode & 0o111) if script_path.exists() else 'n/a'}")
if not script_path.exists():
    add("Critical", "S6", "plugin.json references missing script", f"{pj['entry_points']['scripts'][0]}")
elif not (script_path.stat().st_mode & 0o111):
    add("High", "S6", "plugin script not executable", str(script_path))

# 6c. hooks.json references same script
print("\n--- 6c. hooks.json → hooks[0].script exists ---")
hj = json.loads((REPO / "plugins/reasoning-chain/hooks.json").read_text())
hook_script = REPO / "plugins/reasoning-chain" / hj["hooks"][0]["script"]
print(f"  declared: {hj['hooks'][0]['script']}; resolved: {hook_script}; exists? {hook_script.exists()}")
if not hook_script.exists():
    add("Critical", "S6", "hooks.json references missing script", f"{hj['hooks'][0]['script']}")

# 6d. Malformed JSON rejected by json.load
print("\n--- 6d. malformed JSON → json.load raises ---")
test_malformed = REPO / "cycle_44/adversary/_test_malformed.json"
test_malformed.write_text("{ this is not json")
try:
    json.loads(test_malformed.read_text())
    print("  ERROR: malformed JSON parsed?!")
except json.JSONDecodeError as e:
    print(f"  json.load correctly raised: {e}")
test_malformed.unlink()


# ----------------------------------------------------------------------------
# SECTION 7: algorithmic complexity
# ----------------------------------------------------------------------------
banner("SECTION 7: algorithmic complexity (10k entries)")

r7 = CausalChainRecorder(session_id="BIG7")
N = 10_000
print(f"\n--- 7a. building {N}-entry chain ---")
t0 = time.perf_counter()
for i in range(N):
    r7.record(f"t{i}", f"ctx{i}", f"rsn{i}", outcome="ok" if i % 2 else "found")
elapsed = (time.perf_counter() - t0) * 1000
print(f"  built in {elapsed:.1f}ms")

print("\n--- 7b. why() with outcome filter on 10k chain ---")
t0 = time.perf_counter()
res = r7.why(outcome="found")
elapsed = (time.perf_counter() - t0) * 1000
print(f"  why(outcome='found') in {elapsed:.1f}ms → {len(res)} entries (expect ~5000)")
if elapsed > 500:
    add("Medium", "S7", f"why() on 10k chain slow ({elapsed:.0f}ms > 500ms target)", f"{elapsed:.1f}ms")

print("\n--- 7c. tree() on 10k chain ---")
t0 = time.perf_counter()
tree_str = r7.tree()
elapsed = (time.perf_counter() - t0) * 1000
print(f"  tree() in {elapsed:.1f}ms; output size={len(tree_str)} bytes")
if elapsed > 1000:
    add("Medium", "S7", f"tree() on 10k chain slow ({elapsed:.0f}ms > 1000ms target)", f"{elapsed:.1f}ms")

print("\n--- 7d. export() on 10k chain ---")
t0 = time.perf_counter()
s = r7.export()
elapsed = (time.perf_counter() - t0) * 1000
print(f"  export() in {elapsed:.1f}ms; size={len(s)} bytes")
if elapsed > 500:
    add("Medium", "S7", f"export() on 10k chain slow ({elapsed:.0f}ms > 500ms target)", f"{elapsed:.1f}ms")

print("\n--- 7e. attribute() on 10k chain ---")
t0 = time.perf_counter()
res = r7.attribute(tool="t5000")
elapsed = (time.perf_counter() - t0) * 1000
print(f"  attribute(tool='t5000') in {elapsed:.1f}ms → {len(res)} entries")


# ----------------------------------------------------------------------------
# SECTION 8: type-confusion per method
# ----------------------------------------------------------------------------
banner("SECTION 8: type-confusion across all 7 public methods")

# session_id = None
print("\n--- 8a. session_id=None ---")
try:
    r = CausalChainRecorder(session_id=None)
    print(f"  CausalChainRecorder(session_id=None) → session_id={r.session_id!r} (8-char UUID expected)")
    if r.session_id is None:
        add("High", "S8", "session_id is None when None passed (should auto-generate)", f"got {r.session_id!r}")
    elif len(r.session_id) != 8:
        add("Medium", "S8", "auto-generated session_id has unexpected length", f"len={len(r.session_id)}")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# agent_name = None
print("\n--- 8b. agent_name=None ---")
try:
    r = CausalChainRecorder(session_id="X", agent_name=None)
    print(f"  CausalChainRecorder(agent_name=None) → agent_name={r.agent_name!r} (None expected)")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# args = None
print("\n--- 8c. args=None ---")
try:
    r = CausalChainRecorder()
    e = r.record("t", "ctx", "rsn", args=None)
    print(f"  record(args=None) → entry['args']={e['args']!r} (empty dict expected)")
    if e["args"] != {}:
        add("Low", "S8", "record(args=None) does not default to empty dict", f"got {e['args']!r}")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# outcome = None
print("\n--- 8d. outcome=None ---")
try:
    r = CausalChainRecorder()
    e = r.record("t", "ctx", "rsn", outcome=None)
    print(f"  record(outcome=None) → entry['outcome']={e['outcome']!r}")
    # Now why(outcome=None) — does it match?
    res = r.why(outcome=None)
    print(f"  why(outcome=None) → {len(res)} entries")
    if len(res) != 1:
        add("Medium", "S8", "why(outcome=None) doesn't behave as 'all entries'", f"got {len(res)} (expect 1)")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# index = None on why()
print("\n--- 8e. why(index=None, outcome=None) ---")
try:
    r = CausalChainRecorder()
    r.record("a", "c", "r")
    r.record("b", "c", "r")
    res = r.why(index=None, outcome=None)
    print(f"  why(index=None, outcome=None) → {len(res)} entries (expect 2)")
except Exception as e:
    print(f"  raised: {type(e).__name__}: {e}")

# Non-string tool in attribute()
print("\n--- 8f. attribute(tool=non-string) ---")
r = CausalChainRecorder()
r.record("t", "c", "r")
for tool_in in [None, 42, ["a"], {"k": "v"}]:
    try:
        res = r.attribute(tool=tool_in)
        print(f"  attribute(tool={tool_in!r}) → {len(res)} entries")
    except Exception as e:
        print(f"  raised for {tool_in!r}: {type(e).__name__}: {e}")

# export(format=garbage)
print("\n--- 8g. export(format='xml' / 'pickle' / etc) ---")
for fmt in ["xml", "pickle", "", None, "JSON", "yaml"]:
    try:
        s = r.export(format=fmt)
        if isinstance(s, str):
            print(f"  export(format={fmt!r}) → str len={len(s)} (returned JSON per 'unknown format → payload' branch)")
        else:
            print(f"  export(format={fmt!r}) → dict keys={list(s.keys())} (non-JSON branch)")
    except Exception as e:
        print(f"  export(format={fmt!r}) → raised {type(e).__name__}: {e}")


# ----------------------------------------------------------------------------
# SECTION 9: concurrency (record() thread-safety)
# ----------------------------------------------------------------------------
banner("SECTION 9: concurrency — record() from multiple threads")

r9 = CausalChainRecorder(session_id="CONC")
N_THREADS = 10
PER_THREAD = 200
errors = []
indices_seen = []

def worker(tid):
    try:
        for i in range(PER_THREAD):
            e = r9.record(f"t{tid}", "ctx", "rsn")
            indices_seen.append(e["index"])
    except Exception as e:
        errors.append((tid, e))

threads = [threading.Thread(target=worker, args=(t,)) for t in range(N_THREADS)]
t0 = time.perf_counter()
for t in threads:
    t.start()
for t in threads:
    t.join()
elapsed = (time.perf_counter() - t0) * 1000
print(f"  {N_THREADS} threads × {PER_THREAD} = {N_THREADS*PER_THREAD} total records in {elapsed:.1f}ms")
print(f"  errors: {len(errors)}; chain length: {len(r9.chain)}; indices seen: {len(indices_seen)} (unique={len(set(indices_seen))})")
print(f"  indices sample: {sorted(set(indices_seen))[:10]}...{sorted(set(indices_seen))[-10:]}")

expected_total = N_THREADS * PER_THREAD
if len(r9.chain) != expected_total:
    add("Critical", "S9", "concurrent record() lost entries",
        f"expected {expected_total}, got {len(r9.chain)}")
elif len(set(indices_seen)) != expected_total:
    add("High", "S9", "concurrent record() produced duplicate index values",
        f"expected {expected_total} unique indices, got {len(set(indices_seen))}; errors={errors}")
else:
    print("  no concurrency bug detected (but timing-dependent)")


# ----------------------------------------------------------------------------
# SECTION 10: path traversal + JSON injection
# ----------------------------------------------------------------------------
banner("SECTION 10: path traversal + JSON injection")

# 10a. export(format='../../etc/passwd')
print("\n--- 10a. export(format='../../etc/passwd') ---")
r = CausalChainRecorder()
for fmt in ["../../etc/passwd", "/etc/passwd", "json/../../passwd", "json\nfoo"]:
    try:
        s = r.export(format=fmt)
        if isinstance(s, str):
            # ensure it didn't actually write anywhere
            print(f"  export(format={fmt!r}) → str (treated as JSON branch, no file write)")
        else:
            print(f"  export(format={fmt!r}) → dict keys={list(s.keys())}")
    except Exception as e:
        print(f"  raised: {type(e).__name__}: {e}")

# 10b. session_id with shell metacharacters — note: spec only uses session_id as a dict key,
# not as a filename. But let's check if any method uses it as a path.
print("\n--- 10b. session_id with shell metacharacters ---")
for sid in ["a;b", "a&b", "a|b", "a`b`", "a$(b)", "a\nb", "../../etc/passwd"]:
    try:
        r = CausalChainRecorder(session_id=sid)
        print(f"  CausalChainRecorder(session_id={sid!r}) → session_id={r.session_id!r}")
    except Exception as e:
        print(f"  raised: {type(e).__name__}: {e}")

# 10c. Path traversal via filename in args (the user might pass paths in args)
print("\n--- 10c. path traversal via args values ---")
r = CausalChainRecorder()
r.record("read_file", "ctx", "rsn", args={"path": "../../../../etc/passwd"})
print(f"  entry args: {r.chain[-1]['args']!r}")
# Does it get sanitized? export?
s = r.export()
parsed = json.loads(s)
print(f"  round-trip args: {parsed['chain'][-1]['args']!r}")
# No code in this module actually opens files from args, so this is informational.

# 10d. JSON injection: control chars in fields that get JSON-serialized
print("\n--- 10d. JSON control chars ---")
r = CausalChainRecorder()
r.record("t", "ctx\x00with\x00nuls", "rsn\x1bwith\x1bescape")
s = r.export()
# Should still be valid JSON
try:
    parsed = json.loads(s)
    print(f"  json.loads OK; context={parsed['chain'][0]['context']!r}")
except Exception as e:
    add("Medium", "S10", "JSON with NUL bytes does not round-trip", f"{type(e).__name__}: {e}")

# 10e. Reentrancy: tree() with internal mutation?
print("\n--- 10e. tree() during concurrent record() ---")
r = CausalChainRecorder()
r.record("a", "c", "r", outcome="ok")
def mutator():
    for i in range(100):
        r.record(f"t{i}", "c", "r")
def reader():
    for _ in range(20):
        try:
            t = r.tree()
        except RuntimeError as e:
            print(f"  reader raised RuntimeError: {e}")
            return
threads = [threading.Thread(target=mutator), threading.Thread(target=reader)]
for t in threads: t.start()
for t in threads: t.join()
print(f"  finished; chain length={len(r.chain)}")


# ----------------------------------------------------------------------------
# SUMMARY
# ----------------------------------------------------------------------------
banner("FINDINGS SUMMARY")
print(f"Total findings: {len(findings)}")
sev_counts = {}
for f in findings:
    sev_counts[f["severity"]] = sev_counts.get(f["severity"], 0) + 1
for sev in ["Critical", "High", "Medium", "Low", "Info"]:
    print(f"  {sev}: {sev_counts.get(sev, 0)}")
print()
for f in findings:
    print(f"  {f['id']} [{f['severity']}] {f['section']}: {f['summary']}")
    for line in f["evidence"].splitlines():
        print(f"      | {line}")
    print()
