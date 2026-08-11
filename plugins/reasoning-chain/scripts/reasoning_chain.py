#!/usr/bin/env python3
"""reasoning-chain plugin script entry-point.

This file is referenced by plugins/reasoning-chain/plugin.json (entry_points)
and plugins/reasoning-chain/hooks.json (hook trigger). It exists so that a
plugin loader can resolve the manifest references. The actual logic lives in
the installed ``reasoning_chain`` package (importable after ``pip install -e .``).
"""
from __future__ import annotations

import json
import os
import sys

# ---------------------------------------------------------------------------
# Import-shim: the script's basename (reasoning_chain.py) matches the package
# name, so when Python runs this file as a top-level script it places the
# script's directory on ``sys.path[0]`` and the path-based finder would
# otherwise resolve ``import reasoning_chain`` to *this very file*. We strip
# that directory from sys.path and prepend the directory that holds the real
# package (if we can find it) so the package import works normally.
# ---------------------------------------------------------------------------

_script_dir = os.path.dirname(os.path.abspath(__file__))
sys.path[:] = [p for p in sys.path if os.path.abspath(p) != _script_dir]

# Look for a directory on sys.path that contains a 'reasoning_chain/'
# subdirectory with an __init__.py — that's the installed package root.
_pkg_parent = None
for entry in sys.path:
    if entry and os.path.isdir(os.path.join(entry, "reasoning_chain")) and os.path.isfile(
        os.path.join(entry, "reasoning_chain", "__init__.py")
    ):
        _pkg_parent = entry
        break
if _pkg_parent is not None:
    sys.path.insert(0, _pkg_parent)

from reasoning_chain import CausalChainRecorder, __version__  # noqa: E402


def _build_recorder(payload: dict) -> CausalChainRecorder:
    """Construct a recorder scoped to a plugin-managed session."""
    session_id = payload.get("session_id") or "plugin-default"
    agent_name = payload.get("agent_name")
    return CausalChainRecorder(session_id=session_id, agent_name=agent_name)


def main() -> int:
    """Plugin entry-point: read a JSON record spec from stdin, apply it."""
    if len(sys.argv) > 1 and sys.argv[1] == "--version":
        print(f"reasoning-chain plugin script v{__version__}")
        return 0

    try:
        payload = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as e:
        print(f"reasoning-chain plugin: invalid JSON payload: {e}", file=sys.stderr)
        return 2

    recorder = _build_recorder(payload)
    entry = recorder.record(
        tool=payload.get("tool", "unknown"),
        input_context=payload.get("input_context", ""),
        reasoning=payload.get("reasoning", ""),
        args=payload.get("args", {}),
        outcome=payload.get("outcome", ""),
        output=payload.get("output", ""),
    )
    print(json.dumps({
        "entry_index": entry["index"],
        "session_id": entry["session_id"],
        "version": __version__,
    }))
    return 0


if __name__ == "__main__":
    sys.exit(main())
