"""Compatibility exports for existing notebooks. Use risklens.agent_loop."""
from .agent_loop import (
    TOOLS, TOOL_SPECS, UNREADABLE_REPLY, _safe_text, context_packet,
    execute_tool, run_chat, tool_loop, unreadable,
)
