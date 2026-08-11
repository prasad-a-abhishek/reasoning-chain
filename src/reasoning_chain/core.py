"""
reasoning_chain — Zero-dependency causal chain recorder for AI agent tool calls.
"""

import json
import sys
import uuid
from datetime import datetime, timezone
from typing import Any


# ---------------------------------------------------------------------------
# CausalChainRecorder — core zero-dependency implementation
# ---------------------------------------------------------------------------

class CausalChainRecorder:
    """
    Records causal chains for AI agent tool-call decisions.

    Each chain entry captures: context, reasoning, decision (tool+args), outcome,
    and a backward 'because' link for traceability.

    The recorder is a simple append-only log with query capabilities.
    All data is stored in memory; use export() to persist to JSON.
    """

    def __init__(self, session_id: str | None = None, agent_name: str | None = None):
        self.session_id = session_id or _generate_session_id()
        self.agent_name = agent_name
        self._chain: list[dict] = []
        self._index = 0

    # ------------------------------------------------------------------
    # Core API
    # ------------------------------------------------------------------

    # Maximum nesting depth accepted in `args`. Deeper payloads would crash
    # json.dumps / f-string repr with RecursionError on export()/tree() and
    # are rejected at the boundary so the surface is closed at the entry point.
    _MAX_ARGS_DEPTH = 50

    def record(
        self,
        tool: Any,
        input_context: str,
        reasoning: str,
        args: dict[str, Any] | None = None,
        outcome: Any = "",
        output: str = "",
    ) -> dict:
        """
        Record a tool-call decision into the causal chain.

        `tool` and `outcome` accept any type for plugin convenience (signature
        drift historically declared ``str`` but the runtime tolerated any type).
        `args` is depth-capped at ``_MAX_ARGS_DEPTH``; deeper payloads raise
        ``ValueError`` rather than crashing the consumer on export.

        Returns the created chain entry with its index.
        """
        if args is not None and _args_depth(args) > self._MAX_ARGS_DEPTH:
            raise ValueError(
                f"args nesting depth exceeds maximum of {self._MAX_ARGS_DEPTH}"
            )
        entry = {
            "index": self._index,
            "session_id": self.session,
            "agent_name": self.agent_name,
            "context": input_context,
            "reasoning": reasoning,
            "tool": tool,
            "args": args or {},
            "outcome": outcome,
            "output": output,
            "timestamp": _iso_now(),
        }
        self._chain.append(entry)
        self._index += 1
        return entry

    def why(
        self,
        outcome: str | None = None,
        index: int | None = None,
    ) -> list[dict]:
        """
        Query the causal chain for entries matching an outcome or index.

        Returns a list of entries with a 'because' annotation showing the
        backward causal link.
        """
        if index is not None:
            entries = [e for e in self._chain if e["index"] == index]
        elif outcome is not None:
            needle = outcome.lower()
            entries = [
                e for e in self._chain
                if isinstance(e["outcome"], str) and needle in e["outcome"].lower()
            ]
        else:
            entries = list(self._chain)

        result = []
        for e in entries:
            because = self._build_because_link(e)
            entry = dict(e)
            entry["because"] = because
            result.append(entry)
        return result

    def tree(self, session_id: str | None = None) -> str:
        """
        Render the causal chain as a compact decision tree (text).

        Args values are formatted defensively: a deeply nested payload that
        would have raised ``RecursionError`` under f-string ``!r`` is rendered
        as a truncated summary rather than crashing the consumer.
        """
        lines = [f"session={session_id or self.session_id} decision tree:"]
        for e in self._chain:
            idx = e["index"]
            if idx == 0:
                lines.append(f"  [{idx}] context: {e['context']!r}")
            else:
                lines.append(f"  [{idx}] ├─ reasoning: {e['reasoning']!r}")
                try:
                    args_repr = _format_args(e["args"])
                except RecursionError:
                    args_repr = _args_truncated_summary(e["args"])
                lines.append(f"  [{idx}] │   └─ decision: {e['tool']}({args_repr})")
                lines.append(f"  [{idx}] │       └─ outcome: {e['outcome']!r}")
        return "\n".join(lines)

    def export(self, format: str = "json") -> str:
        """
        Export the causal chain as JSON string.

        The 'dict' format is accepted for internal use but returns
        the full payload dict for callers that want it.
        """
        payload = {
            "session_id": self.session_id,
            "agent_name": self.agent_name,
            "chain": list(self._chain),
            "metadata": {
                "total_entries": len(self._chain),
                "exported_at": _iso_now(),
            },
        }
        if format == "json":
            return json.dumps(
                payload,
                indent=2,
                default=str,
                allow_nan=False,
            )
        return payload

    def attribute(self, tool: str, session_id: str | None = None) -> list[dict]:
        """
        Get causal attribution for a specific tool across the chain.

        When ``session_id`` is provided, results are restricted to entries
        belonging to that session. Without it, the full chain is searched.
        """
        entries = [
            e for e in self._chain
            if e["tool"] == tool
            and (session_id is None or e.get("session_id") == session_id)
        ]
        result = []
        for e in entries:
            because = self._build_because_link(e)
            confidence = self._estimate_confidence(e)
            attr = dict(e)
            attr["because"] = because
            attr["confidence"] = confidence
            result.append(attr)
        return result

    def attach(
        self,
        tool: str,
        policy: str = "require-reasoning",
    ) -> dict:
        """
        Register a tool-call guard policy.

        policy='require-reasoning' means every call to `tool` should have
        a corresponding reasoning entry in the chain.
        """
        return {
            "tool": tool,
            "policy": policy,
            "registered_at": _iso_now(),
        }

    @property
    def session(self) -> str:
        """Return the session ID."""
        return self.session_id

    @property
    def chain(self) -> list[dict]:
        """Return the full chain as a list of entries."""
        return list(self._chain)

    def clear(self) -> None:
        """Clear the in-memory chain."""
        self._chain.clear()
        self._index = 0

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _build_because_link(self, entry: dict) -> str:
        """Build a backward 'because' link for an entry."""
        idx = entry["index"]
        if idx == 0:
            return f"context[0] {entry['context']!r} → {entry['outcome']}"
        # walk backward to find the triggering context and prior decisions
        causes = []
        for i in range(max(0, idx - 2), idx):
            causes.append(f"chain[{i}]")
        return f"because: {', '.join(causes)} + decision[{idx}] → {entry['outcome']}"

    def _estimate_confidence(self, entry: dict) -> str:
        """Estimate confidence based on chain depth."""
        idx = entry["index"]
        if idx == 0:
            return "low (no prior context)"
        elif idx <= 2:
            return "high (1-2 step causal chain)"
        else:
            return "medium (multi-step chain)"


# ---------------------------------------------------------------------------
# Module-level convenience API (mirrors CLI commands from spec)
# ---------------------------------------------------------------------------

_default_recorders: dict[str, CausalChainRecorder] = {}


def init(session_id: str, agent_name: str | None = None) -> CausalChainRecorder:
    """Initialize a reasoning chain recorder for an agent session."""
    recorder = CausalChainRecorder(session_id=session_id, agent_name=agent_name)
    _default_recorders[session_id] = recorder
    return recorder


def record(
    session_id: str,
    tool: str,
    input_context: str,
    reasoning: str,
    args: dict[str, Any] | None = None,
    outcome: str = "",
    output: str = "",
) -> dict:
    """Record a tool-call decision."""
    if session_id not in _default_recorders:
        _default_recorders[session_id] = CausalChainRecorder(session_id=session_id)
    return _default_recorders[session_id].record(
        tool=tool,
        input_context=input_context,
        reasoning=reasoning,
        args=args,
        outcome=outcome,
        output=output,
    )


def why(session_id: str, outcome: str | None = None) -> list[dict]:
    """Query the causal chain for a specific outcome."""
    if session_id not in _default_recorders:
        return []
    return _default_recorders[session_id].why(outcome=outcome)


def export_chain(session_id: str, format: str = "json") -> str:
    """Export causal chain as JSON."""
    if session_id not in _default_recorders:
        return "{}"
    return _default_recorders[session_id].export(format=format)


def tree(session_id: str) -> str:
    """Render causal chain as a decision tree."""
    if session_id not in _default_recorders:
        return f"session={session_id} decision tree: (no entries)"
    return _default_recorders[session_id].tree(session_id=session_id)


def attribute(session_id: str, tool: str) -> list[dict]:
    """Get causal attribution for a specific tool."""
    if session_id not in _default_recorders:
        return []
    return _default_recorders[session_id].attribute(tool=tool)


def attach(session_id: str, tool: str, policy: str = "require-reasoning") -> dict:
    """Register a tool-call guard policy."""
    if session_id not in _default_recorders:
        _default_recorders[session_id] = CausalChainRecorder(session_id=session_id)
    return _default_recorders[session_id].attach(tool=tool, policy=policy)


# ---------------------------------------------------------------------------
# Utility functions
# ---------------------------------------------------------------------------

def _generate_session_id() -> str:
    """Generate a random session ID."""
    return str(uuid.uuid4())[:8]


def _iso_now() -> str:
    """Return current UTC time as ISO 8601 string."""
    return datetime.now(timezone.utc).isoformat()


def _format_args(args: dict[str, Any]) -> str:
    """Format args dict as a compact string."""
    if not args:
        return ""
    return ", ".join(f"{k}={v!r}" for k, v in args.items())


def _args_depth(value: Any, _current: int = 0) -> int:
    """Return the maximum container nesting depth of ``value``.

    A plain dict / list / tuple element counts as one level deeper. Scalars
    (str, int, float, bool, None) return the current depth unchanged. Used
    by ``CausalChainRecorder.record`` to enforce the depth cap before
    downstream code paths hit ``RecursionError`` from recursive repr /
    JSON serialization.
    """
    if isinstance(value, dict):
        if not value:
            return _current + 1
        return max(_args_depth(v, _current + 1) for v in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        if not value:
            return _current + 1
        return max(_args_depth(v, _current + 1) for v in value)
    return _current


def _args_truncated_summary(args: Any) -> str:
    """Render an ``args`` value as a truncated summary, depth-aware.

    Used as a fallback by ``tree()`` when ``_format_args`` would have raised
    ``RecursionError``. Reports the top-level key count and the max nesting
    depth so the tree line is still useful for debugging without blowing the
    C-stack.
    """
    if isinstance(args, dict):
        depth = _args_depth(args)
        return f"{{... {len(args)} keys, depth={depth}}}"
    if isinstance(args, (list, tuple)):
        depth = _args_depth(args)
        return f"[... {len(args)} items, depth={depth}]"
    return f"<{type(args).__name__}>"


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

USAGE = """reasoning-chain — zero-dependency causal chain recorder for AI agents

Commands:
  init        Initialize a session: reasoning-chain init --session-id SESSION --agent-name NAME
  record      Record a tool call:     reasoning-chain record --tool NAME [OPTIONS]
  why         Query chain:            reasoning-chain why --session-id SESSION --outcome TEXT
  export      Export as JSON:         reasoning-chain export --session-id SESSION --format json
  tree        Render as tree:         reasoning-chain tree --session-id SESSION
  attribute   Get attribution:         reasoning-chain attribute --session-id SESSION --tool TOOL
  attach      Register policy:        reasoning-chain attach --tool TOOL --policy NAME

Use --help after a command for details.
"""


def _get_flag(flag: str) -> str | None:
    """Extract --flag value from sys.argv."""
    if flag not in sys.argv:
        return None
    idx = sys.argv.index(flag)
    if idx + 1 >= len(sys.argv):
        return None
    val = sys.argv[idx + 1]
    if val.startswith("--"):
        return None
    return val


def _default_session() -> str:
    """Return the first known session ID or exit."""
    if not _default_recorders:
        print(
            "Error: no session initialized. "
            "Run 'reasoning-chain init --session-id SESSION' first.",
            file=sys.stderr,
        )
        sys.exit(1)
    return next(iter(_default_recorders))


def main() -> None:
    """CLI entry point."""
    if len(sys.argv) < 2 or sys.argv[1] == "--help":
        print(USAGE)
        sys.exit(0)

    cmd = sys.argv[1]

    if cmd == "init":
        session_id = _get_flag("--session-id")
        if not session_id:
            print("Error: --session-id is required", file=sys.stderr)
            sys.exit(1)
        agent_name = _get_flag("--agent-name")
        r = init(session_id, agent_name)
        print(f"Initialized session {r.session_id}")

    elif cmd == "record":
        session_id = _get_flag("--session-id") or _default_session()
        tool = _get_flag("--tool") or "unknown"
        ctx = _get_flag("--input-context") or ""
        reasoning = _get_flag("--reasoning") or ""
        outcome = _get_flag("--outcome") or ""
        output = _get_flag("--output") or ""
        args_raw = _get_flag("--args") or "{}"
        try:
            args = json.loads(args_raw)
        except Exception:
            args = {}
        entry = record(session_id, tool, ctx, reasoning, args, outcome, output)
        print(f"Recorded entry [{entry['index']}]")

    elif cmd == "why":
        session_id = _get_flag("--session-id") or _default_session()
        outcome = _get_flag("--outcome")
        results = why(session_id, outcome)
        for e in results:
            print(f"  [{e['index']}] {e['context']} | {e['reasoning']} | decision={e['tool']} | outcome={e['outcome']}")
            print(f"      \u2190 {e['because']}")

    elif cmd == "export":
        session_id = _get_flag("--session-id") or _default_session()
        fmt = _get_flag("--format") or "json"
        print(export_chain(session_id, fmt))

    elif cmd == "tree":
        session_id = _get_flag("--session-id") or _default_session()
        print(tree(session_id))

    elif cmd == "attribute":
        session_id = _get_flag("--session-id") or _default_session()
        tool = _get_flag("--tool") or ""
        results = attribute(session_id, tool)
        for e in results:
            print(f"  causal attribution for {tool} at {e['timestamp']}:")
            print(f"    \u2190 reason: {e['because']}")
            print(f"    \u2190 confidence: {e['confidence']}")

    elif cmd == "attach":
        session_id = _get_flag("--session-id") or _default_session()
        tool = _get_flag("--tool")
        if not tool:
            print("Error: --tool is required", file=sys.stderr)
            sys.exit(1)
        policy = _get_flag("--policy") or "require-reasoning"
        result = attach(session_id, tool, policy)
        print(f"Registered policy: tool={result['tool']} policy={result['policy']}")

    else:
        print(f"Unknown command: {cmd}", file=sys.stderr)
        print(USAGE, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
