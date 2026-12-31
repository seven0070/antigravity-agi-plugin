"""Antigravity & Claude Code conversation transcript rumination extractor.

Recursively scans JSONL conversation transcripts, extracts clean [USER] and
[ASSISTANT] turns, redacts secrets/API keys, and generates batched manifests
for cognitive reflection and rumination.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

_USER_ROLES: frozenset[str] = frozenset(
    {
        "user",
        "human",
        "user_input",
        "userinput",
        "user_message",
        "usermessage",
        "cortex_step_type_user_input",
    }
)

_ASSISTANT_ROLES: frozenset[str] = frozenset(
    {
        "assistant",
        "model",
        "agent",
        "planner",
        "planner_response",
        "plannerresponse",
        "notify_user",
        "notifyuser",
        "cortex_step_type_planner_response",
        "cortex_step_type_notify_user",
    }
)

_SKIP_ROLES: frozenset[str] = frozenset(
    {
        "tool",
        "tool_use",
        "tool_result",
        "tool_call",
        "function",
        "system",
        "progress",
        "summary",
        "file-history-snapshot",
    }
)

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bAIza[0-9A-Za-z\-_]{8,}\b"),
    re.compile(r"\bsk-(?:proj-|ant-|live-|test-)?[0-9A-Za-z\-_]{10,}\b"),
    re.compile(r"\bgh[pousr]_[0-9A-Za-z_]{10,}\b"),
    re.compile(r"\bgithub_pat_[0-9A-Za-z_]{10,}\b"),
    re.compile(r"\bnvapi-[0-9A-Za-z\-_]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]{16,}=*"),
)

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._-]+")
_MAX_USER_CHARS = 3000
_MAX_ASSISTANT_CHARS = 800


def redact_secrets(text: str) -> str:
    """Redact common API keys and bearer tokens from extracted transcript text."""
    redacted = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups:
            redacted = pattern.sub(r"\1[REDACTED]", redacted)
        else:
            redacted = pattern.sub("[REDACTED]", redacted)
    return redacted


def _is_noise_text(clean: str) -> bool:
    """Return True if text is empty, trivial acknowledgement, or pure system-reminder XML."""
    if not clean or len(clean) <= 3:
        return True
    if clean.startswith("<system-reminder>") and clean.endswith("</system-reminder>"):
        return True
    if clean.startswith("<SYSTEM_MESSAGE>") and clean.endswith("</SYSTEM_MESSAGE>"):
        return True
    return False


def _extract_text_blocks(value: Any) -> list[str]:
    """Extract plain text snippets from strings, content block lists, or nested dicts."""
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        texts: list[str] = []
        for item in value:
            if isinstance(item, str):
                texts.append(item)
            elif isinstance(item, dict):
                block_type = str(item.get("type", "")).strip().lower()
                if block_type in ("tool_use", "tool_result", "tool_call", "thinking"):
                    continue
                if isinstance(item.get("text"), str):
                    texts.append(item["text"])
                elif block_type == "text" and isinstance(item.get("content"), str):
                    texts.append(item["content"])
                elif "item" in item:
                    texts.extend(_extract_text_blocks(item["item"]))
        return texts
    if isinstance(value, dict):
        for key in (
            "modifiedResponse",
            "response",
            "userResponse",
            "message",
            "text",
            "content",
            "items",
            "parts",
        ):
            if key in value and value[key] is not None:
                extracted = _extract_text_blocks(value[key])
                if extracted:
                    return extracted
    return []


def _extract_turns_from_record(record: dict[str, Any]) -> list[tuple[str, str]]:
    """Extract (role, text) pairs from a single JSONL record across Claude and Antigravity schemas."""
    if not isinstance(record, dict):
        return []

    # Unwrap nested step/event containers if present
    if isinstance(record.get("step"), dict) and "type" not in record and "role" not in record:
        record = record["step"]
    elif isinstance(record.get("event"), dict) and "type" not in record and "role" not in record:
        record = record["event"]

    # 1. Claude Code JSONL schema: {"type": "user"|"assistant", "message": {"content": ...}}
    msg_type = str(record.get("type", "")).strip().lower()
    if msg_type in ("user", "assistant") and isinstance(record.get("message"), dict):
        if msg_type == "user" and record.get("isMeta"):
            return []
        texts = _extract_text_blocks(record["message"].get("content"))
        return [(msg_type, t) for t in texts]

    # 2. Explicit Antigravity step payload fields
    turns: list[tuple[str, str]] = []
    if record.get("userInput") is not None:
        for t in _extract_text_blocks(record["userInput"]):
            turns.append(("user", t))
    if record.get("userMessage") is not None:
        for t in _extract_text_blocks(record["userMessage"]):
            turns.append(("user", t))
    if record.get("plannerResponse") is not None:
        for t in _extract_text_blocks(record["plannerResponse"]):
            turns.append(("assistant", t))
    if record.get("notifyUser") is not None:
        for t in _extract_text_blocks(record["notifyUser"]):
            turns.append(("assistant", t))
    if turns:
        return turns

    # 3. Generic Antigravity / role-based event schema
    raw_role = ""
    for role_key in ("role", "sender", "author", "type", "stepType"):
        val = record.get(role_key)
        if isinstance(val, str) and val.strip():
            raw_role = val.strip().lower()
            break

    if not raw_role or raw_role in _SKIP_ROLES:
        return []

    norm_role: str | None = None
    if raw_role in _USER_ROLES:
        if record.get("isMeta"):
            return []
        norm_role = "user"
    elif raw_role in _ASSISTANT_ROLES:
        norm_role = "assistant"

    if norm_role is None:
        return []

    # Pull text from common payload fields
    for field in ("message", "content", "text", "response", "parts", "items", "payload"):
        if field in record and record[field] is not None:
            texts = _extract_text_blocks(record[field])
            if texts:
                return [(norm_role, t) for t in texts]

    return []


def extract_messages(fpath: str | Path) -> list[str]:
    """Extract and redact formatted [USER]/[ASSISTANT] turns from one JSONL transcript."""
    messages: list[str] = []
    with open(fpath, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except (json.JSONDecodeError, ValueError):
                continue
            if not isinstance(record, dict):
                continue

            for role, text in _extract_turns_from_record(record):
                clean = text.strip()
                if _is_noise_text(clean):
                    continue
                safe = redact_secrets(clean)
                if role == "user":
                    messages.append(f"[USER]: {safe[:_MAX_USER_CHARS]}")
                elif role == "assistant":
                    messages.append(f"[ASSISTANT]: {safe[:_MAX_ASSISTANT_CHARS]}")

    return messages


def _parse_optional_date(val: str | date | None) -> date | None:
    if val is None:
        return None
    if isinstance(val, date) and not isinstance(val, datetime):
        return val
    raw = str(val).strip()
    if not raw:
        return None
    return date.fromisoformat(raw)


def _discover_jsonl_files(source_root: Path) -> list[Path]:
    """Recursively find *.jsonl files, skipping transcript_full.jsonl when sibling transcript.jsonl exists."""
    discovered: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(source_root):
        dirnames.sort()
        cur = Path(dirpath)
        fname_set = set(filenames)
        for fname in sorted(filenames):
            if not fname.endswith(".jsonl"):
                continue
            if fname == "transcript_full.jsonl" and "transcript.jsonl" in fname_set:
                continue
            fpath = cur / fname
            if fpath.is_file():
                discovered.append(fpath)
    return discovered


def extract_conversations(
    source_dir: str | Path,
    output_dir: str | Path,
    *,
    batches: int = 5,
    from_date: str | None = None,
    to_date: str | None = None,
    min_size: int = 200,
) -> dict[str, Any]:
    """Recursively extract conversations from Antigravity/Claude JSONL transcripts into batched text files."""
    src_root = Path(source_dir).expanduser().resolve()
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    batch_dir = out_root / "batches"
    batch_dir.mkdir(parents=True, exist_ok=True)

    from_dt = _parse_optional_date(from_date)
    to_dt = _parse_optional_date(to_date)
    num_batches = max(1, int(batches))
    min_bytes = max(0, int(min_size))

    candidates = _discover_jsonl_files(src_root) if src_root.is_dir() else []
    files_scanned = len(candidates)

    filtered: list[Path] = []
    for fpath in candidates:
        try:
            st = fpath.stat()
        except OSError:
            continue
        if st.st_size < min_bytes:
            continue
        if from_dt or to_dt:
            mod_date = datetime.fromtimestamp(st.st_mtime).date()
            if from_dt and mod_date < from_dt:
                continue
            if to_dt and mod_date > to_dt:
                continue
        filtered.append(fpath)

    filtered.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    extracted_paths: list[str] = []
    for idx, fpath in enumerate(filtered):
        messages = extract_messages(fpath)
        if not messages:
            continue
        safe_stem = _SAFE_STEM_RE.sub("_", fpath.stem).strip("_") or "conversation"
        out_path = out_root / f"{idx:03d}_{safe_stem}.txt"
        out_path.write_text("\n\n".join(messages) + "\n", encoding="utf-8")
        extracted_paths.append(str(out_path))

    batch_records: list[dict[str, Any]] = []
    if extracted_paths:
        batch_size = max(1, (len(extracted_paths) + num_batches - 1) // num_batches)
        for batch_idx in range(num_batches):
            chunk = extracted_paths[batch_idx * batch_size : (batch_idx + 1) * batch_size]
            if not chunk:
                continue
            manifest_path = batch_dir / f"batch_{batch_idx}.txt"
            manifest_path.write_text("\n".join(chunk) + "\n", encoding="utf-8")
            batch_records.append(
                {
                    "batch": batch_idx,
                    "manifest": str(manifest_path),
                    "count": len(chunk),
                    "files": chunk,
                }
            )

    return {
        "source_dir": str(src_root),
        "output_dir": str(out_root),
        "files_scanned": files_scanned,
        "conversations_extracted": len(extracted_paths),
        "batches": batch_records,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract user and assistant messages from Antigravity/Claude JSONL transcripts."
    )
    parser.add_argument("source_dir", help="Root directory containing .jsonl conversation files")
    parser.add_argument("output_dir", help="Directory to write extracted text files and batch manifests")
    parser.add_argument("--batches", type=int, default=5, help="Number of batch manifests (default: 5)")
    parser.add_argument("--from", dest="from_date", help="Include files modified on/after YYYY-MM-DD")
    parser.add_argument("--to", dest="to_date", help="Include files modified on/before YYYY-MM-DD")
    parser.add_argument("--min-size", type=int, default=200, help="Minimum file size in bytes (default: 200)")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_arg_parser().parse_args(argv)
    result = extract_conversations(
        args.source_dir,
        args.output_dir,
        batches=args.batches,
        from_date=args.from_date,
        to_date=args.to_date,
        min_size=args.min_size,
    )
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
