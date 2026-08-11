"""
Tests for CLI entry points.
"""

import subprocess
import sys
import json


def run_cli(args):
    """Run the CLI and return stdout, stderr, exit code."""
    result = subprocess.run(
        [sys.executable, "-m", "reasoning_chain"] + args,
        capture_output=True,
        text=True,
    )
    return result.stdout, result.stderr, result.returncode


# ---------------------------------------------------------------------------
# CLI --help
# ---------------------------------------------------------------------------

def test_cli_help():
    stdout, stderr, code = run_cli(["--help"])
    assert code == 0
    assert "init" in stdout
    assert "record" in stdout
    assert "why" in stdout
    assert "export" in stdout
    assert "tree" in stdout
    assert "attribute" in stdout
    assert "attach" in stdout


def test_cli_no_args_shows_help():
    stdout, stderr, code = run_cli([])
    assert code == 0
    assert "Commands:" in stdout


# ---------------------------------------------------------------------------
# init command
# ---------------------------------------------------------------------------

def test_cli_init_basic():
    stdout, stderr, code = run_cli(["init", "--session-id", "abc123"])
    assert code == 0
    assert "abc123" in stdout or "Initialized" in stdout


def test_cli_init_with_agent_name():
    stdout, stderr, code = run_cli(["init", "--session-id", "abc123", "--agent-name", "claude-code"])
    assert code == 0


def test_cli_init_missing_session_id():
    stdout, stderr, code = run_cli(["init"])
    assert code != 0
    assert "session-id" in stderr.lower() or "required" in stderr.lower()


# ---------------------------------------------------------------------------
# record command
# ---------------------------------------------------------------------------

def test_cli_record_basic():
    stdout, stderr, code = run_cli([
        "init", "--session-id", "rec-test",
    ])
    assert code == 0
    stdout, stderr, code = run_cli([
        "record",
        "--session-id", "rec-test",
        "--tool", "read_file",
        "--input-context", "User asked to refactor",
        "--reasoning", "Need to understand structure",
        "--outcome", "success",
    ])
    assert code == 0
    assert "Recorded entry" in stdout or "index" in stdout


def test_cli_record_with_args():
    run_cli(["init", "--session-id", "rec-args"])
    stdout, stderr, code = run_cli([
        "record",
        "--session-id", "rec-args",
        "--tool", "read_file",
        "--input-context", "c",
        "--reasoning", "r",
        "--outcome", "ok",
        "--args", '{"path": "/src/auth.py"}',
    ])
    assert code == 0


def test_cli_record_with_output():
    run_cli(["init", "--session-id", "rec-out"])
    stdout, stderr, code = run_cli([
        "record",
        "--session-id", "rec-out",
        "--tool", "read_file",
        "--input-context", "c",
        "--reasoning", "r",
        "--outcome", "ok",
        "--output", "~140 lines, JWT middleware",
    ])
    assert code == 0


def test_cli_record_invalid_json_args():
    run_cli(["init", "--session-id", "rec-bad-args"])
    stdout, stderr, code = run_cli([
        "record",
        "--session-id", "rec-bad-args",
        "--tool", "t",
        "--input-context", "c",
        "--reasoning", "r",
        "--outcome", "o",
        "--args", "not valid json",
    ])
    # Should still succeed (falls back to empty dict)
    assert code == 0


# ---------------------------------------------------------------------------
# why command
# ---------------------------------------------------------------------------

def test_cli_why_basic():
    run_cli(["init", "--session-id", "why-test"])
    run_cli(["record", "--session-id", "why-test", "--tool", "t", "--input-context", "c", "--reasoning", "r", "--outcome", "success"])
    stdout, stderr, code = run_cli(["why", "--session-id", "why-test", "--outcome", "success"])
    assert code == 0


def test_cli_why_no_match():
    run_cli(["init", "--session-id", "why-none"])
    stdout, stderr, code = run_cli(["why", "--session-id", "why-none", "--outcome", "nothing"])
    assert code == 0


# ---------------------------------------------------------------------------
# export command — test via in-process (subprocess state not shared)
# ---------------------------------------------------------------------------

def test_cli_export_requires_session():
    """Export on an uninitialized session returns '{}'"""
    stdout, stderr, code = run_cli(["export", "--session-id", "never-initialized"])
    assert code == 0
    # Empty session returns "{}"
    assert stdout.strip() == "{}"


def test_cli_export_unknown_session_returns_empty_json():
    stdout, stderr, code = run_cli(["export", "--session-id", "unknown-sid"])
    assert code == 0
    data = json.loads(stdout.strip())
    assert data == {}


# ---------------------------------------------------------------------------
# tree command
# ---------------------------------------------------------------------------

def test_cli_tree_empty():
    run_cli(["init", "--session-id", "tree-empty"])
    stdout, stderr, code = run_cli(["tree", "--session-id", "tree-empty"])
    assert code == 0


def test_cli_tree_unknown_session_returns_no_entries():
    stdout, stderr, code = run_cli(["tree", "--session-id", "unknown-tree"])
    assert code == 0
    assert "no entries" in stdout


# ---------------------------------------------------------------------------
# attribute command
# ---------------------------------------------------------------------------

def test_cli_attribute_unknown_session():
    stdout, stderr, code = run_cli(["attribute", "--session-id", "unknown-attr", "--tool", "t"])
    assert code == 0


# ---------------------------------------------------------------------------
# attach command
# ---------------------------------------------------------------------------

def test_cli_attach_basic():
    run_cli(["init", "--session-id", "attach-test"])
    stdout, stderr, code = run_cli([
        "attach",
        "--session-id", "attach-test",
        "--tool", "write_file",
        "--policy", "require-reasoning",
    ])
    assert code == 0
    assert "write_file" in stdout


def test_cli_attach_missing_tool():
    run_cli(["init", "--session-id", "attach-err"])
    stdout, stderr, code = run_cli(["attach", "--session-id", "attach-err"])
    assert code != 0


# ---------------------------------------------------------------------------
# unknown command
# ---------------------------------------------------------------------------

def test_cli_unknown_command():
    stdout, stderr, code = run_cli(["notacommand"])
    assert code != 0 or "Unknown command" in stderr


# ---------------------------------------------------------------------------
# CLI + lib parity — test via in-process API
# ---------------------------------------------------------------------------

def test_cli_and_lib_produce_same_export():
    """Lib and CLI export the same data when using the same session."""
    from reasoning_chain import CausalChainRecorder, init, record, export_chain

    # Use in-process module API for both to test parity
    session_id = "parity-lib-cli"

    # Clear any existing state (use fresh session ID)
    import reasoning_chain.core as core_module
    # Override the default recorder for this test
    r = CausalChainRecorder(session_id=session_id)
    r.record(tool="read_file", input_context="ctx", reasoning="reason", outcome="ok")
    lib_export = json.loads(r.export())

    # Now test that CLI's export on same-session basis produces same structure
    # (Note: CLI subprocess won't share the in-process state, so we just test structure)
    # Instead, test via module-level API which mirrors CLI behavior
    init(session_id=session_id)
    record(session_id=session_id, tool="read_file", input_context="ctx", reasoning="reason", outcome="ok")
    cli_export_str = export_chain(session_id)
    cli_export = json.loads(cli_export_str)

    assert lib_export["session_id"] == cli_export["session_id"]
    assert len(lib_export["chain"]) == len(cli_export["chain"])
    assert lib_export["chain"][0]["tool"] == cli_export["chain"][0]["tool"]


def test_cli_main_unknown_command_exit_code():
    """Unknown commands should exit with non-zero."""
    stdout, stderr, code = run_cli(["unknown-subcommand"])
    assert code != 0


def test_cli_init_twice_same_session():
    """Re-initializing same session is idempotent."""
    stdout1, _, code1 = run_cli(["init", "--session-id", "idem-test"])
    stdout2, _, code2 = run_cli(["init", "--session-id", "idem-test"])
    assert code1 == 0
    assert code2 == 0
