"""The one place Linis talks to a language model: a LOCAL Ollama over plain HTTP.

Rules (PRD S10):
- Only localhost / 127.0.0.1 / ::1 is ever contacted (``ensure_local`` runs first, every call).
- Standard library only (``urllib``): no SDKs, no API keys, nothing leaves this laptop.
- Errors become ``LLMError`` with a friendly, fixable message.
"""

from __future__ import annotations

import json
import re
import socket
from typing import Any, Callable
from urllib.parse import urlparse

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
KEEP_ALIVE = "10m"

# A bigger context (tool list + history) and a cap on answer length: small models
# can otherwise ramble until the timeout.
CHAT_OPTIONS = {"temperature": 0, "num_ctx": 4096, "num_predict": 700, "repeat_penalty": 1.15}
TOO_SLOW = "The local AI took too long to answer. Try a shorter question, or try again."

NOT_RUNNING = "Ollama isn't running. Start the Ollama app (or run: ollama serve) and try again."


class LLMError(Exception):
    """Something the user can fix (Ollama not running, model not pulled, bad URL).

    ``kind`` is one of: not_local, not_running, model_missing, http, bad_answer, timeout.
    """

    def __init__(self, message: str, kind: str = "http"):
        super().__init__(message)
        self.kind = kind


def ensure_local(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    if host not in LOCAL_HOSTS:
        raise LLMError(f"Refusing to use {url}: Linis only talks to a local Ollama (localhost). "
                       "Nothing leaves this laptop.", "not_local")
    return url.rstrip("/")


def _direct(url: str) -> str:
    """``localhost`` -> ``127.0.0.1`` for the actual connection. Windows tries ``::1`` first and
    Ollama listens on IPv4 only, which cost about 2 seconds on every single request."""
    return re.sub(r"(?i)^(https?://)localhost(?=[:/]|$)", r"\g<1>127.0.0.1", url)


def _open(url: str, endpoint: str, model: str, payload: dict, timeout: float):
    import urllib.error
    import urllib.request

    req = urllib.request.Request(f"{_direct(url)}{endpoint}", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise LLMError(f"Model {model} isn't installed. Run: ollama pull {model}", "model_missing") from e
        raise LLMError(f"Ollama answered with HTTP {e.code}.", "http") from e
    except (socket.timeout, TimeoutError) as e:
        raise LLMError(TOO_SLOW, "timeout") from e
    except urllib.error.URLError as e:
        if isinstance(e.reason, (socket.timeout, TimeoutError)):
            raise LLMError(TOO_SLOW, "timeout") from e
        raise LLMError(NOT_RUNNING, "not_running") from e
    except ConnectionError as e:
        raise LLMError(NOT_RUNNING, "not_running") from e


def _read_json(resp) -> dict:
    try:
        with resp:
            return json.loads(resp.read().decode("utf-8", "replace"))
    except (socket.timeout, TimeoutError) as e:
        raise LLMError(TOO_SLOW, "timeout") from e
    except ConnectionError as e:
        raise LLMError(NOT_RUNNING, "not_running") from e
    except (json.JSONDecodeError, TypeError) as e:
        raise LLMError("The model didn't answer in the expected format. Try again.", "bad_answer") from e


def generate(url: str, model: str, system: str, prompt: str, *, timeout: float = 120.0,
             format: str | None = "json") -> str:
    """One-shot ``/api/generate`` (non-streaming). Returns the raw ``response`` text."""
    url = ensure_local(url)
    payload: dict[str, Any] = {"model": model, "system": system, "prompt": prompt, "stream": False,
                               "options": {"temperature": 0}, "keep_alive": KEEP_ALIVE}
    if format:
        payload["format"] = format
    data = _read_json(_open(url, "/api/generate", model, payload, timeout))
    return data.get("response", "") if isinstance(data, dict) else ""


# Best first. All free, all run on a 6 GB GPU. Chosen when ollama_model is "auto".
# 3b first: it fits a 6 GB GPU entirely (7b spills onto the CPU), answers about twice as fast and
# scored the same on devtools/eval_chat (v1.2.1). Bigger models can still be picked in settings.
PREFERRED_MODELS = ("qwen2.5:3b", "qwen2.5:7b", "llama3.1:8b")
FALLBACK_MODEL = "qwen2.5:3b"
_installed_cache: dict[str, list[str]] = {}


def warm(url: str, model: str, timeout: float = 90.0) -> None:
    """Load the model now (no prompt), so the first chat answer doesn't wait for it. Best effort."""
    url = ensure_local(url)
    try:
        _read_json(_open(url, "/api/generate", model,
                         {"model": model, "keep_alive": KEEP_ALIVE, "options": CHAT_OPTIONS}, timeout))
    except LLMError:
        pass


def unload(url: str, model: str, timeout: float = 30.0) -> None:
    """Ask Ollama to unload a model now (keep_alive 0); the next call loads it fresh."""
    url = ensure_local(url)
    try:
        _read_json(_open(url, "/api/generate", model, {"model": model, "keep_alive": 0}, timeout))
    except LLMError:
        pass


def installed_models(url: str, timeout: float = 3.0) -> list[str]:
    """Names of the models Ollama has installed (``/api/tags``); [] if it can't tell."""
    import urllib.error
    import urllib.request

    url = ensure_local(url)
    if url in _installed_cache:
        return _installed_cache[url]
    try:
        with urllib.request.urlopen(f"{_direct(url)}/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        names = [m["name"] for m in data.get("models", []) if isinstance(m, dict) and "name" in m]
    except Exception:
        return []
    _installed_cache[url] = names
    return names


def resolve_model(url: str, setting: str | None) -> str:
    """The model to use: the user's setting, or for "auto" the best installed one."""
    if setting and setting != "auto":
        return setting
    have = {n.removesuffix(":latest") for n in installed_models(url)}
    return next((m for m in PREFERRED_MODELS if m in have), FALLBACK_MODEL)


def _norm_tool_calls(calls) -> list[dict]:
    """Ollama tool calls -> [{"name": str, "arguments": dict | str}]."""
    out = []
    for c in calls or []:
        fn = c.get("function", c) if isinstance(c, dict) else {}
        name = fn.get("name") if isinstance(fn, dict) else None
        if not name:
            continue
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except json.JSONDecodeError:
                pass  # left as a string: the agent reports "bad arguments" to the model
        out.append({"name": str(name), "arguments": args})
    return out


def chat(url: str, model: str, messages: list[dict], tools: list[dict] | None = None, *,
         timeout: float = 180.0, on_token: Callable[[str], None] | None = None) -> dict:
    """``/api/chat``. Returns {"role": "assistant", "content": str, "tool_calls": [{"name", "arguments"}]}.

    With ``on_token`` the answer is streamed and each text chunk is passed to it as it arrives.
    """
    url = ensure_local(url)
    payload: dict[str, Any] = {"model": model, "messages": messages, "stream": on_token is not None,
                               "options": CHAT_OPTIONS, "keep_alive": KEEP_ALIVE}
    if tools:
        payload["tools"] = tools
    resp = _open(url, "/api/chat", model, payload, timeout)
    if on_token is None:
        data = _read_json(resp)
        msg = data.get("message") if isinstance(data, dict) else None
        if not isinstance(msg, dict):
            raise LLMError("The model didn't answer in the expected format. Try again.", "bad_answer")
        return {"role": "assistant", "content": str(msg.get("content") or ""),
                "tool_calls": _norm_tool_calls(msg.get("tool_calls"))}

    content: list[str] = []
    calls: list = []
    try:
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line:
                    continue
                chunk = json.loads(line)
                if chunk.get("error"):
                    raise LLMError(f"Ollama error: {chunk['error']}", "http")
                msg = chunk.get("message") or {}
                piece = msg.get("content") or ""
                if piece:
                    content.append(piece)
                    on_token(piece)
                calls.extend(msg.get("tool_calls") or [])
                if chunk.get("done"):
                    break
    except (socket.timeout, TimeoutError) as e:
        raise LLMError(TOO_SLOW, "timeout") from e
    except ConnectionError as e:
        raise LLMError(NOT_RUNNING, "not_running") from e
    except json.JSONDecodeError as e:
        raise LLMError("The model didn't answer in the expected format. Try again.", "bad_answer") from e
    return {"role": "assistant", "content": "".join(content), "tool_calls": _norm_tool_calls(calls)}
