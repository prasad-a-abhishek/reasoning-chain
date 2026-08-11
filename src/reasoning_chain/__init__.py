"""
reasoning_chain — Zero-dependency causal chain recorder for AI agent tool calls.

CausalChainRecorder attaches a lightweight trace to every tool call at runtime:
- input context fragment
- reasoning prompt
- chosen tool + args
- actual outcome

This enables post-hoc "why did the agent do X?" queries without logging
megabytes of raw transcript.

All scripts are 100% zero-dependency Python standard library.
"""

__version__ = "0.1.0"
from reasoning_chain.core import (
    CausalChainRecorder,
    init,
    record,
    why,
    export_chain,
    tree,
    attribute,
    attach,
)

__all__ = [
    "CausalChainRecorder",
    "init",
    "record",
    "why",
    "export_chain",
    "tree",
    "attribute",
    "attach",
]
