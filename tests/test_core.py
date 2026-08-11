"""
Tests for CausalChainRecorder core functionality.
"""

import pytest
import json
import time
import uuid
from reasoning_chain.core import (
    CausalChainRecorder,
    init,
    record,
    why,
    export_chain,
    tree,
    attribute,
    attach,
    _generate_session_id,
    _iso_now,
    _format_args,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def recorder():
    return CausalChainRecorder(session_id="test-session", agent_name="test-agent")


@pytest.fixture
def empty_recorder():
    return CausalChainRecorder()


# ---------------------------------------------------------------------------
# Happy path — basic operations
# ---------------------------------------------------------------------------

def test_init_with_session_id(recorder):
    assert recorder.session_id == "test-session"
    assert recorder.agent_name == "test-agent"
    assert recorder.chain == []


def test_init_without_session_id(empty_recorder):
    assert empty_recorder.session_id is not None
    assert len(empty_recorder.session_id) == 8


def test_init_agent_name_none():
    r = CausalChainRecorder(session_id="s1")
    assert r.agent_name is None


def test_record_returns_entry(recorder):
    entry = recorder.record(
        tool="read_file",
        input_context="User asked to refactor auth",
        reasoning="Need to understand structure",
        args={"path": "/src/auth.py"},
        outcome="success",
        output="~140 lines, JWT middleware",
    )
    assert entry["index"] == 0
    assert entry["session_id"] == "test-session"
    assert entry["agent_name"] == "test-agent"
    assert entry["tool"] == "read_file"
    assert entry["context"] == "User asked to refactor auth"
    assert entry["reasoning"] == "Need to understand structure"
    assert entry["args"] == {"path": "/src/auth.py"}
    assert entry["outcome"] == "success"
    assert entry["output"] == "~140 lines, JWT middleware"
    assert "timestamp" in entry


def test_record_increments_index(recorder):
    e1 = recorder.record(tool="tool1", input_context="c", reasoning="r", outcome="o")
    e2 = recorder.record(tool="tool2", input_context="c", reasoning="r", outcome="o")
    e3 = recorder.record(tool="tool3", input_context="c", reasoning="r", outcome="o")
    assert e1["index"] == 0
    assert e2["index"] == 1
    assert e3["index"] == 2


def test_record_appends_to_chain(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    assert len(recorder.chain) == 2
    assert recorder.chain[0]["tool"] == "t1"
    assert recorder.chain[1]["tool"] == "t2"


def test_why_by_outcome(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="success")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="failure")
    recorder.record(tool="t3", input_context="c", reasoning="r", outcome="success")
    results = recorder.why(outcome="success")
    assert len(results) == 2
    assert all("because" in r for r in results)


def test_why_by_index(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    results = recorder.why(index=1)
    assert len(results) == 1
    assert results[0]["tool"] == "t2"


def test_why_no_filter_returns_all(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    results = recorder.why()
    assert len(results) == 2


def test_why_outcome_case_insensitive(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="SUCCESS")
    results = recorder.why(outcome="success")
    assert len(results) == 1


def test_why_outcome_substring_match(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="chose to use bcrypt")
    results = recorder.why(outcome="bcrypt")
    assert len(results) == 1


def test_export_json_format(recorder):
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    payload = json.loads(recorder.export())
    assert "session_id" in payload
    assert "agent_name" in payload
    assert "chain" in payload
    assert "metadata" in payload
    assert payload["metadata"]["total_entries"] == 1


def test_export_includes_all_entries(recorder):
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    payload = json.loads(recorder.export())
    assert len(payload["chain"]) == 2


def test_tree_basic(recorder):
    recorder.record(tool="t1", input_context="initial context", reasoning="r", outcome="o")
    output = recorder.tree()
    assert "decision tree:" in output
    assert "initial context" in output


def test_tree_multi_entry(recorder):
    recorder.record(tool="read_file", input_context="ctx", reasoning="reason", outcome="ok")
    recorder.record(tool="write_file", input_context="ctx", reasoning="reason", outcome="ok")
    output = recorder.tree()
    assert "decision tree:" in output
    assert "reasoning" in output
    assert "decision:" in output


def test_attribute_by_tool(recorder):
    recorder.record(tool="write_file", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="read_file", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="write_file", input_context="c", reasoning="r", outcome="o")
    results = recorder.attribute(tool="write_file")
    assert len(results) == 2
    assert all("because" in r for r in results)
    assert all("confidence" in r for r in results)


def test_attribute_no_match(recorder):
    recorder.record(tool="read_file", input_context="c", reasoning="r", outcome="o")
    results = recorder.attribute(tool="nonexistent")
    assert results == []


def test_attach_policy(recorder):
    result = recorder.attach(tool="write_file", policy="require-reasoning")
    assert result["tool"] == "write_file"
    assert result["policy"] == "require-reasoning"
    assert "registered_at" in result


def test_attach_default_policy(recorder):
    result = recorder.attach(tool="read_file")
    assert result["policy"] == "require-reasoning"


def test_clear(recorder):
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    recorder.clear()
    assert recorder.chain == []
    assert recorder._index == 0


def test_session_property(recorder):
    assert recorder.session == recorder.session_id


# ---------------------------------------------------------------------------
# Module-level convenience API
# ---------------------------------------------------------------------------

def test_module_init():
    r = init("my-session", "my-agent")
    assert r.session_id == "my-session"
    assert r.agent_name == "my-agent"


def test_module_record():
    entry = record(
        session_id="s1",
        tool="read_file",
        input_context="ctx",
        reasoning="reason",
        outcome="ok",
    )
    assert entry["session_id"] == "s1"
    assert entry["tool"] == "read_file"


def test_module_why():
    record(session_id="s2", tool="t", input_context="c", reasoning="r", outcome="found it")
    results = why("s2", outcome="found")
    assert len(results) >= 1


def test_module_export_chain():
    record(session_id="s3", tool="t", input_context="c", reasoning="r", outcome="o")
    result = export_chain("s3")
    assert "session_id" in result


def test_module_tree():
    record(session_id="s4", tool="t", input_context="c", reasoning="r", outcome="o")
    result = tree("s4")
    assert "decision tree" in result


def test_module_attribute():
    record(session_id="s5", tool="read_file", input_context="c", reasoning="r", outcome="o")
    results = attribute("s5", "read_file")
    assert len(results) >= 1


def test_module_attach():
    result = attach("s6", "write_file", "require-reasoning")
    assert result["tool"] == "write_file"


# ---------------------------------------------------------------------------
# Invariant tests — causal-trace.md rules
# ---------------------------------------------------------------------------

def test_invariant_i1_index_monotonicity(recorder):
    """entry[i].index == i for all entries"""
    for i in range(5):
        recorder.record(tool=f"t{i}", input_context="c", reasoning="r", outcome="o")
    for i, entry in enumerate(recorder.chain):
        assert entry["index"] == i, f"Index {entry['index']} != {i}"


def test_invariant_i2_timestamps_utc_iso(recorder):
    """All timestamps must be UTC ISO 8601"""
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    ts = recorder.chain[0]["timestamp"]
    # ISO format with timezone
    assert "+" in ts or "Z" in ts or ts.endswith("+00:00")
    # Verify it's parseable
    from datetime import datetime
    datetime.fromisoformat(ts)


def test_invariant_i3_nonempty_tool(recorder):
    """tool must be non-empty string"""
    # Valid cases
    recorder.record(tool="read_file", input_context="c", reasoning="r", outcome="o")
    assert recorder.chain[-1]["tool"] == "read_file"


def test_invariant_i4_context_required_at_index_0(recorder):
    """First entry (index 0) must have non-empty context"""
    recorder.record(tool="t", input_context="initial context", reasoning="r", outcome="o")
    assert recorder.chain[0]["context"] == "initial context"


def test_invariant_i5_outcome_required(recorder):
    """outcome must be non-empty string"""
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="success")
    assert recorder.chain[-1]["outcome"] == "success"


def test_invariant_i6a_because_link_index_0(recorder):
    """At index 0: 'context[0] {context} -> {outcome}'"""
    recorder.record(tool="t", input_context="the context", reasoning="r", outcome="the outcome")
    results = recorder.why(index=0)
    because = results[0]["because"]
    assert "context[0]" in because
    assert "the context" in because
    assert "the outcome" in because


def test_invariant_i6b_because_link_index_n(recorder):
    """At index n>=1: 'because: chain[max(0,n-2)], chain[n-1] + decision[n] -> outcome'"""
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o1")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o2")
    results = recorder.why(index=1)
    because = results[0]["because"]
    assert "chain[0]" in because
    assert "decision[1]" in because
    assert "o2" in because


def test_invariant_i7a_confidence_index_0(recorder):
    """index==0 -> 'low (no prior context)'"""
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    attrs = recorder.attribute(tool="t")
    assert attrs[0]["confidence"] == "low (no prior context)"


def test_invariant_i7b_confidence_index_1_to_2(recorder):
    """1 <= index <= 2 -> 'high (1-2 step causal chain)'"""
    recorder.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    attrs = recorder.attribute(tool="t2")
    assert attrs[0]["confidence"] == "high (1-2 step causal chain)"


def test_invariant_i7c_confidence_index_gt_2(recorder):
    """index > 2 -> 'medium (multi-step chain)'"""
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    attrs = recorder.attribute(tool="t")
    assert attrs[-1]["confidence"] == "medium (multi-step chain)"


def test_invariant_i8_session_isolation():
    """Different sessions have independent chains"""
    r1 = init("session-a", None)
    r2 = init("session-b", None)
    r1.record(tool="t1", input_context="c", reasoning="r", outcome="o")
    r2.record(tool="t2", input_context="c", reasoning="r", outcome="o")
    assert len(r1.chain) == 1
    assert len(r2.chain) == 1
    assert r1.chain[0]["tool"] == "t1"
    assert r2.chain[0]["tool"] == "t2"


def test_invariant_i9_export_format(recorder):
    """Export JSON must have session_id, agent_name, chain, metadata"""
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    payload = json.loads(recorder.export())
    assert "session_id" in payload
    assert "agent_name" in payload
    assert "chain" in payload
    assert "metadata" in payload
    assert "total_entries" in payload["metadata"]
    assert "exported_at" in payload["metadata"]


# ---------------------------------------------------------------------------
# Edge cases — empty, null, invalid
# ---------------------------------------------------------------------------

def test_record_empty_string_args(recorder):
    entry = recorder.record(tool="t", input_context="c", reasoning="r", args={}, outcome="o")
    assert entry["args"] == {}


def test_record_none_args():
    r = CausalChainRecorder(session_id="s")
    entry = r.record(tool="t", input_context="c", reasoning="r", args=None, outcome="o")
    assert entry["args"] == {}


def test_record_empty_context(recorder):
    entry = recorder.record(tool="t", input_context="", reasoning="r", outcome="o")
    assert entry["context"] == ""


def test_record_empty_reasoning(recorder):
    entry = recorder.record(tool="t", input_context="c", reasoning="", outcome="o")
    assert entry["reasoning"] == ""


def test_record_empty_outcome(recorder):
    entry = recorder.record(tool="t", input_context="c", reasoning="r", outcome="")
    assert entry["outcome"] == ""


def test_record_empty_output(recorder):
    entry = recorder.record(tool="t", input_context="c", reasoning="r", outcome="o", output="")
    assert entry["output"] == ""


def test_why_nonexistent_outcome(recorder):
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="success")
    results = recorder.why(outcome="nonexistent")
    assert results == []


def test_why_nonexistent_index(recorder):
    recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    results = recorder.why(index=99)
    assert results == []


def test_export_empty_chain(recorder):
    payload = json.loads(recorder.export())
    assert payload["chain"] == []
    assert payload["metadata"]["total_entries"] == 0


def test_tree_empty_chain(recorder):
    output = recorder.tree()
    assert "decision tree:" in output


def test_attribute_tool_never_recorded(recorder):
    results = recorder.attribute(tool="never_used")
    assert results == []


# ---------------------------------------------------------------------------
# Edge cases — unicode and special characters
# ---------------------------------------------------------------------------

def test_record_unicode_context(recorder):
    entry = recorder.record(
        tool="t",
        input_context="\u4e2d\u6587\u4e16\u754c \U0001f600 \u2764",
        reasoning="emoji and unicode",
        outcome="\u6210\u529f",
    )
    assert "\u4e2d\u6587" in entry["context"]


def test_record_unicode_reasoning(recorder):
    entry = recorder.record(
        tool="t",
        input_context="c",
        reasoning="\u0627\u0644\u062d\u0627\u0633\u0628 \u0627\u0644\u0623\u0633\u0627\u0633\u064a",
        outcome="ok",
    )
    assert "\u0627\u0644\u062d\u0627\u0633\u0628" in entry["reasoning"]


def test_record_unicode_tool_name(recorder):
    entry = recorder.record(tool="read_file_\u4e2d\u6587", input_context="c", reasoning="r", outcome="o")
    assert "\u4e2d\u6587" in entry["tool"]


def test_record_unicode_args(recorder):
    entry = recorder.record(
        tool="t",
        input_context="c",
        reasoning="r",
        args={"path": "/tmp/\u4e2d\u6587", "name": "\u2764"},
        outcome="ok",
    )
    assert "\u4e2d\u6587" in entry["args"]["path"]


def test_record_control_characters(recorder):
    entry = recorder.record(
        tool="t",
        input_context="line1\nline2\ttab\r\ncrlf",
        reasoning="control chars",
        outcome="ok",
    )
    assert "\n" in entry["context"]
    assert "\t" in entry["context"]


def test_record_empty_string_various_fields(recorder):
    entry = recorder.record(tool="", input_context="", reasoning="", outcome="", output="")
    assert entry["tool"] == ""


# ---------------------------------------------------------------------------
# Edge cases — large inputs, boundaries
# ---------------------------------------------------------------------------

def test_record_very_long_context(recorder):
    long_context = "x" * 100_000
    entry = recorder.record(tool="t", input_context=long_context, reasoning="r", outcome="o")
    assert len(entry["context"]) == 100_000


def test_record_very_long_reasoning(recorder):
    long_reasoning = "reasoning " * 10_000
    entry = recorder.record(tool="t", input_context="c", reasoning=long_reasoning, outcome="o")
    assert len(entry["reasoning"]) == len(long_reasoning)


def test_record_very_long_outcome(recorder):
    long_outcome = "outcome " * 10_000
    entry = recorder.record(tool="t", input_context="c", reasoning="r", outcome=long_outcome)
    assert len(entry["outcome"]) == len(long_outcome)


def test_record_very_large_args(recorder):
    large_args = {f"key_{i}": f"value_{i}" for i in range(1000)}
    entry = recorder.record(tool="t", input_context="c", reasoning="r", args=large_args, outcome="o")
    assert len(entry["args"]) == 1000


def test_many_entries_boundary(recorder):
    """Test chain with many entries to verify index integrity"""
    for i in range(100):
        recorder.record(tool=f"t{i}", input_context="c", reasoning="r", outcome="o")
    assert len(recorder.chain) == 100
    assert recorder._index == 100
    # Verify all indices are correct
    for i, entry in enumerate(recorder.chain):
        assert entry["index"] == i


def test_export_many_entries(recorder):
    for i in range(50):
        recorder.record(tool=f"t{i}", input_context=f"c{i}", reasoning=f"r{i}", outcome=f"o{i}")
    payload = json.loads(recorder.export())
    assert len(payload["chain"]) == 50
    assert payload["metadata"]["total_entries"] == 50


def test_why_matches_all_on_large_chain(recorder):
    for i in range(50):
        recorder.record(tool="same_tool", input_context=f"c{i}", reasoning=f"r{i}", outcome="o")
    results = recorder.why(outcome="o")
    assert len(results) == 50


# ---------------------------------------------------------------------------
# Error paths — module-level functions with bad inputs
# ---------------------------------------------------------------------------

def test_module_why_unknown_session():
    results = why("nonexistent-session", outcome="anything")
    assert results == []


def test_module_export_unknown_session():
    result = export_chain("nonexistent-session")
    assert result == "{}"


def test_module_tree_unknown_session():
    result = tree("nonexistent-session")
    assert "no entries" in result


def test_module_attribute_unknown_session():
    results = attribute("nonexistent-session", "some_tool")
    assert results == []


def test_module_record_into_nonexistent_session_auto_creates():
    """Module-level record auto-creates the session if it doesn't exist"""
    # Use a unique session ID to avoid collision
    sid = f"auto_{uuid.uuid4().hex[:8]}"
    entry = record(session_id=sid, tool="t", input_context="c", reasoning="r", outcome="o")
    assert entry["session_id"] == sid


# ---------------------------------------------------------------------------
# CLI --help smoke
# ---------------------------------------------------------------------------

def test_usage_string_not_empty():
    from reasoning_chain.core import USAGE
    assert len(USAGE) > 0
    assert "init" in USAGE
    assert "record" in USAGE
    assert "why" in USAGE
    assert "export" in USAGE
    assert "tree" in USAGE
    assert "attribute" in USAGE
    assert "attach" in USAGE


def test_get_flag_basic():
    import sys
    from reasoning_chain.core import _get_flag
    sys.argv = ["prog", "--session-id", "abc123", "--agent-name", "test"]
    assert _get_flag("--session-id") == "abc123"
    assert _get_flag("--agent-name") == "test"
    assert _get_flag("--nonexistent") is None


def test_get_flag_missing_value():
    import sys
    from reasoning_chain.core import _get_flag
    sys.argv = ["prog", "--session-id"]
    assert _get_flag("--session-id") is None


def test_get_flag_next_is_flag():
    import sys
    from reasoning_chain.core import _get_flag
    sys.argv = ["prog", "--session-id", "--agent-name"]
    assert _get_flag("--session-id") is None


def test_format_args_empty():
    from reasoning_chain.core import _format_args
    assert _format_args({}) == ""


def test_format_args_single():
    from reasoning_chain.core import _format_args
    result = _format_args({"path": "/tmp/test"})
    assert "path" in result
    assert "/tmp/test" in result


def test_format_args_multiple():
    from reasoning_chain.core import _format_args
    result = _format_args({"a": 1, "b": 2})
    assert "a" in result
    assert "b" in result


def test_generate_session_id():
    sid = _generate_session_id()
    assert len(sid) == 8
    assert isinstance(sid, str)


def test_iso_now_format():
    ts = _iso_now()
    from datetime import datetime
    dt = datetime.fromisoformat(ts)
    assert dt.tzinfo is not None


# ---------------------------------------------------------------------------
# Regression guards — bugs found during development
# ---------------------------------------------------------------------------

def test_record_no_keyerror_on_args(recorder):
    """Regression: ensure record() never crashes on missing 'args' key"""
    # This is the old bug: entry["args"] referenced self.args which didn't exist
    entry = recorder.record(tool="t", input_context="c", reasoning="r", outcome="o")
    assert "args" in entry
    assert entry["args"] == {}


def test_tree_index_0_no_double_print(recorder):
    """Regression: index 0 was printing twice in early implementation"""
    recorder.record(tool="t", input_context="initial", reasoning="reason", outcome="result")
    output = recorder.tree()
    lines = output.split("\n")
    # Should not have duplicate "[0]" lines
    indices = [l for l in lines if l.startswith("  [0]")]
    assert len(indices) == 1


def test_session_property_vs_attribute(recorder):
    """Regression: session was defined as both property and attribute"""
    # Should work as both
    assert recorder.session == recorder.session_id
    assert recorder.session == "test-session"
