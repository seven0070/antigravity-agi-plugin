"""Shared I/O, workspace derivation, atomic scratch state, and hashing helpers for hooks."""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
if str(PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(PLUGIN_ROOT))

try:
    import fcntl
except ImportError:  # pragma: no cover - non-POSIX fallback
    fcntl = None  # type: ignore[assignment]


def _resolve_fallback_data_dir() -> Path:
    """Resolve persistent plugin data directory via core.store or env fallback."""
    try:
        from core.store import resolve_data_dir

        return resolve_data_dir()
    except Exception:
        for env_key in ("PLUGIN_DATA", "AGI_DATA_DIR"):
            raw = os.environ.get(env_key, "").strip()
            if raw:
                path = Path(raw).expanduser()
                path.mkdir(parents=True, exist_ok=True)
                return path
        path = Path.home() / ".gemini" / "config" / "antigravity-agi" / "data"
        path.mkdir(parents=True, exist_ok=True)
        return path


def read_hook_input_with_status() -> tuple[dict[str, Any], bool]:
    """Read and parse JSON object from stdin, returning (payload, is_valid)."""
    try:
        raw = sys.stdin.read()
    except Exception:
        return {}, False
    if not raw or not raw.strip():
        return {}, False
    try:
        parsed = json.loads(raw)
    except Exception:
        return {}, False
    if not isinstance(parsed, dict):
        return {}, False
    return parsed, True


def read_hook_input() -> dict[str, Any]:
    """Read hook input JSON dict from stdin, failing open to {} on empty/malformed input."""
    parsed, _ = read_hook_input_with_status()
    return parsed


def emit_hook_output(payload: dict[str, Any]) -> None:
    """Write a single JSON object to stdout and flush cleanly."""
    sys.stdout.write(json.dumps(payload, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def derive_workspace_key(hook_input: dict[str, Any]) -> str:
    """Derive canonical workspace key: workspacePaths[0], else cwd, else 'global'."""
    if not isinstance(hook_input, dict):
        return "global"
    ws_paths = hook_input.get("workspacePaths")
    if isinstance(ws_paths, list) and ws_paths:
        first = ws_paths[0]
        if isinstance(first, str) and first.strip():
            return first.strip()
    cwd = hook_input.get("cwd")
    if isinstance(cwd, str) and cwd.strip():
        return cwd.strip()
    return "global"


def derive_conversation_id(hook_input: dict[str, Any]) -> str:
    """Return the conversation ID key used to partition hook scratch state."""
    if not isinstance(hook_input, dict):
        return "default"
    conv_id = hook_input.get("conversationId")
    if isinstance(conv_id, str) and conv_id.strip():
        return conv_id.strip()
    return "default"


def scratch_state_path(hook_input: dict[str, Any]) -> Path:
    """Return <artifactDirectoryPath>/scratch/.agi_hook_state.json or data_dir fallback."""
    if isinstance(hook_input, dict):
        art_dir = hook_input.get("artifactDirectoryPath")
        if isinstance(art_dir, str) and art_dir.strip():
            return Path(art_dir.strip()).expanduser() / "scratch" / ".agi_hook_state.json"
    return _resolve_fallback_data_dir() / "scratch" / ".agi_hook_state.json"


def _read_all_state(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_scratch_state(hook_input: dict[str, Any]) -> dict[str, Any]:
    """Load per-conversation hook scratch state from disk; returns {} on miss/error."""
    path = scratch_state_path(hook_input)
    conv_id = derive_conversation_id(hook_input)
    all_state = _read_all_state(path)
    conv_state = all_state.get(conv_id)
    if isinstance(conv_state, dict):
        return dict(conv_state)
    return {}


def save_scratch_state(hook_input: dict[str, Any], state: dict[str, Any]) -> None:
    """Atomically persist per-conversation hook scratch state using temp file + os.replace."""
    path = scratch_state_path(hook_input)
    conv_id = derive_conversation_id(hook_input)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.parent / ".agi_hook_state.lock"

    lock_fd = None
    try:
        if fcntl is not None:
            lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o600)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)

        all_state = _read_all_state(path)
        all_state[conv_id] = dict(state)

        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(path.parent),
                prefix=".agi_hook_state_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                json.dump(all_state, tmp_file, ensure_ascii=False, sort_keys=True)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, path)
            tmp_path = None
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
    except Exception:
        # Fail open: hook state persistence must never crash a hook.
        return
    finally:
        if lock_fd is not None:
            try:
                if fcntl is not None:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass


def tool_signature(tool_call: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 prefix over (name, canonical sorted JSON args)."""
    if not isinstance(tool_call, dict):
        name = ""
        args: Any = None
    else:
        raw_name = tool_call.get("name")
        name = str(raw_name) if raw_name is not None else ""
        args = tool_call.get("args")
    canonical = json.dumps(
        {"name": name, "args": args},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def text_hash(text: str) -> str:
    """Compute a deterministic 16-hex SHA-256 digest for arbitrary text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def truncate_text(text: str, max_chars: int) -> str:
    """Normalize whitespace slightly and truncate text cleanly to max_chars."""
    clean = " ".join(str(text).split())
    if len(clean) <= max_chars:
        return clean
    if max_chars <= 3:
        return clean[:max_chars]
    return clean[: max_chars - 3].rstrip() + "..."
