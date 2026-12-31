"""Native Antigravity lifecycle hooks for the Antigravity AGI Cognitive OS."""

from .common import (
    derive_conversation_id,
    derive_workspace_key,
    emit_hook_output,
    load_scratch_state,
    read_hook_input,
    save_scratch_state,
    scratch_state_path,
    tool_signature,
)

__all__ = [
    "derive_conversation_id",
    "derive_workspace_key",
    "emit_hook_output",
    "load_scratch_state",
    "read_hook_input",
    "save_scratch_state",
    "scratch_state_path",
    "tool_signature",
]
