"""AI providers: bring your own key, any provider (or none).

Two adapters cover almost everything:
- OpenAI-compatible chat completions: Gemini (Google's OpenAI-compatible endpoint), OpenAI,
  OpenRouter, Groq, Mistral, DeepSeek, local servers, or any compatible URL.
- Anthropic Messages API (Claude).

Both support tool (function) calling, which the coach uses to read your data.
Model names are configuration: defaults are suggestions and can be changed in Settings.
"""

import ipaddress
import json
import socket
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import httpx


@dataclass(frozen=True, slots=True)
class Preset:
    label: str
    kind: str  # "openai" | "anthropic"
    base_url: str
    default_model: str
    key_help: str


PRESETS: dict[str, Preset] = {
    "gemini": Preset(
        "Google Gemini",
        "openai",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "gemini-flash-latest",
        "Create a key in Google AI Studio (aistudio.google.com).",
    ),
    "openai": Preset(
        "OpenAI",
        "openai",
        "https://api.openai.com/v1",
        "",
        "Create a key at platform.openai.com; enter the model you want to use.",
    ),
    "anthropic": Preset(
        "Anthropic Claude",
        "anthropic",
        "https://api.anthropic.com/v1",
        "claude-opus-5-5",
        "Create a key at console.anthropic.com.",
    ),
    "openrouter": Preset(
        "OpenRouter (many models)",
        "openai",
        "https://openrouter.ai/api/v1",
        "",
        "Create a key at openrouter.ai; enter any model id they list.",
    ),
    "groq": Preset(
        "Groq", "openai", "https://api.groq.com/openai/v1", "", "Create a key at console.groq.com."
    ),
    "mistral": Preset(
        "Mistral", "openai", "https://api.mistral.ai/v1", "", "Create a key at console.mistral.ai."
    ),
    "deepseek": Preset(
        "DeepSeek",
        "openai",
        "https://api.deepseek.com/v1",
        "",
        "Create a key at platform.deepseek.com.",
    ),
    "custom": Preset(
        "Other OpenAI-compatible",
        "openai",
        "",
        "",
        "Any OpenAI-compatible endpoint (public https URL).",
    ),
}


class AIError(RuntimeError):
    """Safe-to-show provider error (never includes the key)."""


@dataclass(slots=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    extra_content: dict[str, Any] | None = None


@dataclass(slots=True)
class Reply:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    tokens: int = 0


@dataclass(frozen=True, slots=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]


def check_custom_url(url: str) -> str:
    """Only public https endpoints (prevents the server calling internal addresses)."""
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise AIError("Custom AI URL must start with https://")
    for info in socket.getaddrinfo(parsed.hostname, 443):
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise AIError("Custom AI URL must be a public address")
    return url.rstrip("/")


class Provider:
    """One chat turn with optional tools.

    Messages use a neutral internal format: {"role": "user" | "assistant" | "tool",
    "content": str, optional "tool_calls": [...], optional "tool_call_id": str}.
    """

    def __init__(
        self,
        preset_id: str,
        api_key: str,
        model: str = "",
        base_url: str = "",
        transport: httpx.BaseTransport | None = None,
        *,
        thinking: str = "",
    ) -> None:
        if preset_id not in PRESETS or preset_id == "none":
            raise AIError("Unknown AI provider")
        if not api_key:
            raise AIError("Add your API key in Settings to use the AI coach")
        self.preset = PRESETS[preset_id]
        self.model = model or self.preset.default_model
        if not self.model:
            raise AIError("Enter a model name for this provider in Settings")
        self.thinking = thinking if thinking in ("minimal", "low", "medium", "high") else ""
        self.base_url = (
            check_custom_url(base_url) if preset_id == "custom" else self.preset.base_url
        )
        self._key = api_key
        self._http = httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0), transport=transport)

    def __repr__(self) -> str:
        return f"Provider({self.preset.label}, {self.model}, key=<redacted>)"

    def close(self) -> None:
        self._http.close()

    def chat(
        self, system: str, messages: list[dict[str, Any]], tools: list[Tool], max_tokens: int = 1200
    ) -> Reply:
        if self.preset.kind == "anthropic":
            return self._anthropic(system, messages, tools, max_tokens)
        return self._openai(system, messages, tools, max_tokens)

    def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        try:
            resp = self._http.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise AIError(
                "Could not reach the AI provider; the coach continues without AI"
            ) from exc
        if resp.status_code in (401, 403):
            raise AIError("The AI provider rejected your API key; check it in Settings")
        if resp.status_code == 429:
            raise AIError("AI provider rate limit or quota reached; try again later")
        if resp.status_code >= 400:
            detail = ""
            try:
                err = resp.json()
                msg = (
                    err[0].get("error", {}).get("message")
                    if isinstance(err, list) and err
                    else err.get("error", {}).get("message")
                    if isinstance(err, dict)
                    else ""
                )
                if isinstance(msg, str) and msg.strip():
                    detail = f": {msg.strip()[:160]}"
            except ValueError:
                pass
            raise AIError(f"AI provider error ({resp.status_code}){detail}")
        result: dict[str, Any] = resp.json()
        return result

    # ---- OpenAI-compatible (Gemini, OpenAI, OpenRouter, ...) ----
    def _openai(
        self, system: str, messages: list[dict[str, Any]], tools: list[Tool], max_tokens: int
    ) -> Reply:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            if m["role"] == "tool":
                msgs.append(
                    {"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]}
                )
            elif m.get("tool_calls"):
                tc_list = []
                for c in m["tool_calls"]:
                    item: dict[str, Any] = {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"]),
                        },
                    }
                    if c.get("extra_content"):
                        item["extra_content"] = c["extra_content"]
                    tc_list.append(item)
                msgs.append(
                    {
                        "role": "assistant",
                        "content": m.get("content") or None,
                        "tool_calls": tc_list,
                    }
                )
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        body: dict[str, Any] = {"model": self.model, "messages": msgs, "max_tokens": max_tokens}
        if self.thinking:
            body["reasoning_effort"] = self.thinking
        if tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
        data = self._post(
            f"{self.base_url}/chat/completions", {"Authorization": f"Bearer {self._key}"}, body
        )
        msg = (data.get("choices") or [{}])[0].get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            try:
                args = json.loads(c["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(
                ToolCall(
                    c.get("id", c["function"]["name"]),
                    c["function"]["name"],
                    args,
                    c.get("extra_content"),
                )
            )
        tokens = int((data.get("usage") or {}).get("total_tokens") or 0)
        return Reply(msg.get("content") or "", calls, tokens)

    # ---- Anthropic Messages API ----
    def _anthropic(
        self, system: str, messages: list[dict[str, Any]], tools: list[Tool], max_tokens: int
    ) -> Reply:
        msgs: list[dict[str, Any]] = []
        for m in messages:
            if m["role"] == "tool":
                block = {
                    "type": "tool_result",
                    "tool_use_id": m["tool_call_id"],
                    "content": m["content"],
                }
                if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                    msgs[-1]["content"].append(block)
                else:
                    msgs.append({"role": "user", "content": [block]})
            elif m.get("tool_calls"):
                content: list[dict[str, Any]] = (
                    [{"type": "text", "text": m["content"]}] if m.get("content") else []
                )
                content += [
                    {"type": "tool_use", "id": c["id"], "name": c["name"], "input": c["arguments"]}
                    for c in m["tool_calls"]
                ]
                msgs.append({"role": "assistant", "content": content})
            else:
                msgs.append({"role": m["role"], "content": m["content"]})
        body: dict[str, Any] = {
            "model": self.model,
            "system": system,
            "messages": msgs,
            "max_tokens": max_tokens,
        }
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.parameters}
                for t in tools
            ]
        data = self._post(
            f"{self.base_url}/messages",
            {"x-api-key": self._key, "anthropic-version": "2023-06-01"},
            body,
        )
        text = "".join(
            b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"
        )
        calls = [
            ToolCall(b["id"], b["name"], b.get("input") or {})
            for b in data.get("content", [])
            if b.get("type") == "tool_use"
        ]
        usage = data.get("usage") or {}
        return Reply(
            text, calls, int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))
        )
