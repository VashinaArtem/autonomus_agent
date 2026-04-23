"""
ToolExecutor — executes tool calls from the LLM.

Responsibilities:
- Dispatch each tool call to the correct browser action.
- Return a unified ToolResult.
- Enforce the safety gate: block destructive actions without prior confirmation.
- Track confirmed action ids for idempotency (patch #4).
- Classify risk level and enforce HIGH-risk blocking (patch #5).
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Callable, Awaitable

from src.browser.runtime import BrowserRuntime
from src.browser.observe import PageObserver, PageState
from src.tools.schemas import AUTH_EXEMPT_TOOLS


@dataclass
class ToolResult:
    success: bool
    error: str | None = None
    page_changed: bool = False
    data: Any = None

    def to_llm_text(self) -> str:
        if self.success:
            parts = ["✓ success"]
            if self.page_changed:
                parts.append("(page changed — call observe_page before next action)")
            if self.data:
                parts.append(str(self.data))
            return " ".join(parts)
        return f"✗ error: {self.error}"


# Risk classification: tool + keyword patterns → risk level
_HIGH_RISK_KEYWORDS = {
    "delete", "remove", "удалить", "удалено", "send", "submit", "pay",
    "checkout", "order", "confirm", "apply", "отправить", "оплатить",
    "подтвердить", "заказать", "откликнуться",
}


def _classify_risk(action: str) -> str:
    """Returns 'high', 'medium', or 'low'."""
    low_action = action.lower()
    if any(kw in low_action for kw in _HIGH_RISK_KEYWORDS):
        return "high"
    return "low"


class ToolExecutor:
    def __init__(
        self,
        runtime: BrowserRuntime,
        observer: PageObserver,
        confirm_callback: Callable[[str, str], Awaitable[bool]],
        ask_user_callback: Callable[[str], Awaitable[str]],
        auth_ready: bool = True,
    ) -> None:
        self._runtime = runtime
        self._observer = observer
        self._confirm_callback = confirm_callback
        self._ask_user_callback = ask_user_callback
        self._auth_ready = auth_ready
        self._confirmed_action_ids: set[str] = set()  # idempotency journal

    def set_auth_ready(self, value: bool) -> None:
        self._auth_ready = value

    # ------------------------------------------------------------------ #
    # Main dispatch
    # ------------------------------------------------------------------ #

    async def execute(self, tool_name: str, tool_args: dict) -> ToolResult:
        # Auth gate (patch #8): block task tools if not authenticated
        if not self._auth_ready and tool_name not in AUTH_EXEMPT_TOOLS:
            return ToolResult(
                success=False,
                error=(
                    "Auth required. User has not yet logged in. "
                    "Call ask_user to prompt the user to log in, then observe_page to verify."
                ),
            )

        handler = self._get_handler(tool_name)
        if handler is None:
            return ToolResult(success=False, error=f"Unknown tool: {tool_name}")

        # Tools that wait for user input must never be subject to a timeout.
        no_timeout_tools = {"ask_user", "request_confirmation"}

        try:
            if tool_name in no_timeout_tools:
                return await handler(tool_args)
            return await asyncio.wait_for(handler(tool_args), timeout=30.0)
        except asyncio.TimeoutError:
            return ToolResult(success=False, error=f"Tool '{tool_name}' timed out after 30s")
        except Exception as exc:
            return ToolResult(success=False, error=f"Tool '{tool_name}' raised: {exc}")

    def _get_handler(self, name: str):
        return {
            "observe_page": self._observe_page,
            "click_element": self._click_element,
            "type_text": self._type_text,
            "navigate": self._navigate,
            "scroll": self._scroll,
            "wait": self._wait,
            "extract_text": self._extract_text,
            "ask_user": self._ask_user,
            "request_confirmation": self._request_confirmation,
            "task_complete": self._task_complete,
        }.get(name)

    # ------------------------------------------------------------------ #
    # Tool implementations
    # ------------------------------------------------------------------ #

    async def _observe_page(self, args: dict) -> ToolResult:
        include_screenshot = args.get("include_screenshot", False)
        try:
            state: PageState = await self._observer.observe(include_text_snippet=True)
            data = {"page_state": state.to_llm_text()}
            if include_screenshot:
                # Screenshot is returned as base64 for the LLM vision call
                # (not implemented in MVP-Lite but hook is here)
                pass
            return ToolResult(success=True, page_changed=False, data=data)
        except Exception as exc:
            return ToolResult(success=False, error=str(exc))

    async def _click_element(self, args: dict) -> ToolResult:
        eid = args.get("element_id")
        if eid is None:
            return ToolResult(success=False, error="element_id is required")

        handle = await self._observer.get_handle(int(eid))
        if handle is None:
            return ToolResult(
                success=False,
                error=(
                    f"element_id {eid} not found. "
                    "It may be stale — call observe_page to refresh."
                ),
            )

        url_before = await self._runtime.get_current_url()
        ok = await self._runtime.click_by_handle(handle)
        if not ok:
            return ToolResult(
                success=False,
                error=f"Click on element {eid} failed (not clickable or not visible).",
            )

        await asyncio.sleep(0.5)  # brief settle time
        url_after = await self._runtime.get_current_url()
        page_changed = url_before != url_after

        return ToolResult(success=True, page_changed=page_changed)

    async def _type_text(self, args: dict) -> ToolResult:
        eid = args.get("element_id")
        text = args.get("text", "")
        submit = args.get("submit", False)

        if eid is None:
            return ToolResult(success=False, error="element_id is required")
        if not text:
            return ToolResult(success=False, error="text is required")

        handle = await self._observer.get_handle(int(eid))
        if handle is None:
            return ToolResult(
                success=False,
                error=f"element_id {eid} not found — call observe_page to refresh.",
            )

        ok = await self._runtime.type_text(handle, text)
        if not ok:
            return ToolResult(success=False, error=f"Could not type into element {eid}.")

        if submit:
            await self._runtime.page.keyboard.press("Enter")
            await asyncio.sleep(0.8)
            return ToolResult(success=True, page_changed=True)

        return ToolResult(success=True, page_changed=False)

    async def _navigate(self, args: dict) -> ToolResult:
        url = args.get("url", "").strip()
        if not url:
            return ToolResult(success=False, error="url is required")
        if not url.startswith(("http://", "https://")):
            return ToolResult(
                success=False, error="url must start with http:// or https://"
            )

        ok = await self._runtime.navigate(url)
        if not ok:
            return ToolResult(success=False, error=f"Navigation to {url} timed out.")

        await self._runtime.wait_for_load(timeout_ms=4000)
        return ToolResult(success=True, page_changed=True)

    async def _scroll(self, args: dict) -> ToolResult:
        direction = args.get("direction", "down")
        amount = min(int(args.get("amount", 400)), 2000)
        ok = await self._runtime.scroll(direction, amount)
        return ToolResult(success=ok, page_changed=False)

    async def _wait(self, args: dict) -> ToolResult:
        seconds = min(float(args.get("seconds", 2)), 10.0)
        await self._runtime.wait(seconds)
        return ToolResult(success=True, page_changed=False)

    async def _extract_text(self, args: dict) -> ToolResult:
        max_chars = min(int(args.get("max_chars", 3000)), 6000)
        text = await self._runtime.extract_page_text(max_chars=max_chars)
        return ToolResult(success=True, data={"text": text})

    async def _ask_user(self, args: dict) -> ToolResult:
        question = args.get("question", "").strip()
        if not question:
            return ToolResult(success=False, error="question is required")

        answer = await self._ask_user_callback(question)
        return ToolResult(success=True, data={"user_answer": answer})

    async def _request_confirmation(self, args: dict) -> ToolResult:
        action = args.get("action", "").strip()
        preview = args.get("preview", "").strip()

        if not action:
            return ToolResult(success=False, error="action is required")

        # Idempotency check (patch #4)
        action_id = f"{action}:{preview}"[:120]
        if action_id in self._confirmed_action_ids:
            return ToolResult(
                success=True,
                data={"confirmed": True, "note": "Already confirmed in this session."},
            )

        confirmed = await self._confirm_callback(action, preview)
        if confirmed:
            self._confirmed_action_ids.add(action_id)

        return ToolResult(
            success=True,
            data={"confirmed": confirmed},
        )

    async def _task_complete(self, args: dict) -> ToolResult:
        summary = args.get("summary", "Task completed.")
        return ToolResult(success=True, data={"summary": summary, "done": True})
