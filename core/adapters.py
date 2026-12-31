"""Optional external reasoning adapters (pure stdlib, graceful local degradation)."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_NVIDIA_MODEL = "meta/llama-3.1-70b-instruct"
NVIDIA_CHAT_URL = "https://integrate.api.nvidia.com/v1/chat/completions"

_NO_KEY_REASON = (
    "No optional external API key configured; core plugin operates 100% locally."
)


def _redact_secret(message: str, secret: str) -> str:
    if not secret:
        return message
    return message.replace(secret, "[REDACTED]")


def _call_gemini(
    prompt: str,
    *,
    system: str,
    api_key: str,
    model: str,
    timeout_sec: int,
) -> dict[str, Any]:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
    }
    if system.strip():
        payload["systemInstruction"] = {"parts": [{"text": system}]}

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    candidates = body.get("candidates") or []
    parts_text: list[str] = []
    if candidates:
        content = candidates[0].get("content") or {}
        for part in content.get("parts") or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                parts_text.append(part["text"])

    return {
        "available": True,
        "provider": "gemini",
        "model": model,
        "text": "\n".join(parts_text).strip(),
    }


def _call_nvidia(
    prompt: str,
    *,
    system: str,
    api_key: str,
    model: str,
    timeout_sec: int,
) -> dict[str, Any]:
    messages: list[dict[str, str]] = []
    if system.strip():
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model,
        "messages": messages,
    }

    req = urllib.request.Request(
        NVIDIA_CHAT_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    choices = body.get("choices") or []
    text = ""
    if choices:
        msg = choices[0].get("message") or {}
        text = str(msg.get("content") or "").strip()

    return {
        "available": True,
        "provider": "nvidia",
        "model": model,
        "text": text,
    }


def optional_external_reason(
    prompt: str,
    *,
    system: str = "",
    provider: str = "auto",
    model: str | None = None,
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Invoke an optional Gemini or NVIDIA endpoint if configured, else degrade cleanly."""
    clean_provider = (provider or "auto").strip().lower()
    if clean_provider not in ("auto", "gemini", "nvidia"):
        return {
            "available": False,
            "provider": provider,
            "reason": f"Unsupported provider {provider!r}; expected 'auto', 'gemini', or 'nvidia'.",
        }

    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    nvidia_key = os.environ.get("NVIDIA_API_KEY", "").strip()

    selected: str | None = None
    api_key = ""

    if clean_provider == "auto":
        if gemini_key:
            selected = "gemini"
            api_key = gemini_key
        elif nvidia_key:
            selected = "nvidia"
            api_key = nvidia_key
    elif clean_provider == "gemini" and gemini_key:
        selected = "gemini"
        api_key = gemini_key
    elif clean_provider == "nvidia" and nvidia_key:
        selected = "nvidia"
        api_key = nvidia_key

    if selected is None or not api_key:
        return {
            "available": False,
            "provider": provider,
            "reason": _NO_KEY_REASON,
        }

    chosen_model = (
        model.strip()
        if isinstance(model, str) and model.strip()
        else (
            os.environ.get("AGI_GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip()
            or DEFAULT_GEMINI_MODEL
            if selected == "gemini"
            else os.environ.get("AGI_NVIDIA_MODEL", DEFAULT_NVIDIA_MODEL).strip()
            or DEFAULT_NVIDIA_MODEL
        )
    )

    try:
        if selected == "gemini":
            return _call_gemini(
                prompt,
                system=system,
                api_key=api_key,
                model=chosen_model,
                timeout_sec=int(timeout_sec),
            )
        return _call_nvidia(
            prompt,
            system=system,
            api_key=api_key,
            model=chosen_model,
            timeout_sec=int(timeout_sec),
        )
    except urllib.error.HTTPError as exc:
        safe_reason = _redact_secret(f"HTTP {exc.code}: {exc.reason}", api_key)
        return {
            "available": False,
            "provider": selected,
            "model": chosen_model,
            "reason": f"External request failed ({safe_reason})",
        }
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        safe_reason = _redact_secret(str(exc), api_key)
        return {
            "available": False,
            "provider": selected,
            "model": chosen_model,
            "reason": f"External request failed ({safe_reason})",
        }
