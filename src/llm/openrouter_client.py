"""
OpenRouter LLM client — wraps the OpenAI-compatible Chat Completions API.

Adapter contract (patch #1):
- All responses are normalised into internal ModelMessage / ModelToolCall types.
- Orchestrator never touches raw API response dicts.
- Non-streaming mode only (patch #14).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import httpx

from src.config.settings import Settings


# ------------------------------------------------------------------ #
# Internal normalised types
# ------------------------------------------------------------------ #

@dataclass
class ModelToolCall:
    call_id: str
    name: str
    arguments: dict


@dataclass
class ModelMessage:
    role: str          # "assistant", "user", "tool"
    content: str | None = None
    tool_calls: list[ModelToolCall] = field(default_factory=list)
    tool_call_id: str | None = None  # for role=="tool" results
    stop_reason: str = ""  # "stop", "tool_calls", "length", "error"


# ------------------------------------------------------------------ #
# Conversation history helpers
# ------------------------------------------------------------------ #

def user_message(content: str) -> dict:
    return {"role": "user", "content": content}


def assistant_message(raw: dict) -> dict:
    """Pass through raw assistant dict (including tool_calls) for history."""
    return raw


def tool_result_message(call_id: str, content: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def system_message(content: str) -> dict:
    return {"role": "system", "content": content}


# ------------------------------------------------------------------ #
# Client
# ------------------------------------------------------------------ #

class OpenRouterClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._http = httpx.AsyncClient(
            base_url=settings.openrouter_base_url,
            headers={
                "Authorization": f"Bearer {settings.openrouter_api_key}",
                "Content-Type": "application/json",
                "HTTP-Referer": "https://github.com/autonomous-agent",
                "X-Title": "AutonomousAgent",
            },
            timeout=90.0,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def chat(
        self,
        messages: list[dict],
        tools: list[dict],
        max_tokens: int = 2048,
    ) -> ModelMessage:
        """
        Send a chat completion request and return a normalised ModelMessage.
        Non-streaming mode only.
        """
        payload: dict[str, Any] = {
            "model": self._settings.model,
            "messages": messages,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        try:
            resp = await self._http.post("/chat/completions", json=payload)
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            body = exc.response.text[:400]
            return ModelMessage(
                role="assistant",
                content=None,
                stop_reason="error",
                tool_calls=[],
            )
        except Exception as exc:
            return ModelMessage(
                role="assistant",
                content=str(exc),
                stop_reason="error",
            )

        return self._parse_response(resp.json())

    def _parse_response(self, data: dict) -> ModelMessage:
        """Normalise raw API response into ModelMessage."""
        try:
            choice = data["choices"][0]
            raw_msg = choice["message"]
            stop_reason = choice.get("finish_reason", "stop")

            content = raw_msg.get("content") or None
            raw_tool_calls = raw_msg.get("tool_calls") or []

            tool_calls = []
            for tc in raw_tool_calls:
                fn = tc.get("function", {})
                try:
                    args = json.loads(fn.get("arguments", "{}"))
                except json.JSONDecodeError:
                    args = {}
                tool_calls.append(
                    ModelToolCall(
                        call_id=tc.get("id", ""),
                        name=fn.get("name", ""),
                        arguments=args,
                    )
                )

            if tool_calls:
                stop_reason = "tool_calls"

            return ModelMessage(
                role="assistant",
                content=content,
                tool_calls=tool_calls,
                stop_reason=stop_reason,
                # Store raw message dict for history (includes tool_calls in API format)
            )
        except (KeyError, IndexError) as exc:
            return ModelMessage(
                role="assistant",
                content=f"Parse error: {exc} | raw: {str(data)[:200]}",
                stop_reason="error",
            )

    def build_history_entry(self, model_msg: ModelMessage, raw_response: dict | None = None) -> dict:
        """
        Build the assistant dict for conversation history.
        Must include tool_calls in the exact format the API returned,
        so subsequent tool_result messages reference correct call_ids.
        """
        entry: dict[str, Any] = {"role": "assistant"}
        if model_msg.content:
            entry["content"] = model_msg.content
        if model_msg.tool_calls:
            entry["tool_calls"] = [
                {
                    "id": tc.call_id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }
                for tc in model_msg.tool_calls
            ]
        return entry
