"""
Orchestrator — the main agent loop.

Loop contract: observe → reason → act → verify → repeat.

Implements:
- All stop conditions (max_steps, runtime, failures, token budget).
- Re-observe after page_changed (patch #2).
- Verify contract (patch #3).
- Multi-tool handling with max_tools_per_turn limit (patch #13).
- Model response guardrails for malformed/no-tool responses (patch #10).
- Final completion gate (patch #12).
"""
from __future__ import annotations

import asyncio
import time
from typing import Callable, Awaitable

from src.agent.context_manager import ContextManager
from src.browser.observe import PageObserver
from src.browser.runtime import BrowserRuntime
from src.config.settings import Settings
from src.llm.openrouter_client import (
    OpenRouterClient,
    ModelMessage,
    user_message,
    tool_result_message,
    system_message,
)
from src.logging.trace_logger import TraceLogger
from src.tools.executor import ToolExecutor, ToolResult
from src.tools.schemas import TOOL_DEFINITIONS


SYSTEM_PROMPT = """You are an autonomous browser agent. You control a real web browser to complete tasks for the user.

RULES:
1. The current page state is injected automatically at the start of every step as [Current page]. Do NOT call observe_page unless a tool just returned page_changed=true. Calling observe_page when the page has not changed wastes a step.
2. Use element_id values ONLY from the most recent [Current page] or observe_page response. IDs reset on every new observation.
3. Never hardcode selectors, URLs, or button texts. Discover everything dynamically.
4. Before any destructive or irreversible action (delete, send, submit, pay, apply, confirm order), you MUST call request_confirmation with a clear preview.
5. If you need information you don't have, call ask_user.
6. When the task is fully complete, call task_complete with a detailed summary.
7. Work autonomously. Do not ask for permission for safe, reversible actions.

RECOVERY:
- If a tool returns an error, call observe_page to refresh, then try an alternative approach.
- If you are stuck after 3 attempts on the same action, call ask_user.

SCROLLING:
- The element list shows elements visible in the current viewport first, then others.
- To see elements lower on the page, call scroll(direction="down") then observe_page.

CONTEXT:
- element_id values reset after each observe_page call.
- page_changed=true in a tool result means you MUST call observe_page before the next click/type.
"""


class StopReason:
    TASK_COMPLETE = "task_complete"
    MAX_STEPS = "max_steps"
    MAX_RUNTIME = "max_runtime"
    MAX_FAILURES = "max_failures"
    TOKEN_BUDGET = "token_budget"
    USER_ABORT = "user_abort"
    ERROR = "error"


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        runtime: BrowserRuntime,
        observer: PageObserver,
        executor: ToolExecutor,
        llm: OpenRouterClient,
        logger: TraceLogger,
        print_callback: Callable[[str], None],
    ) -> None:
        self._settings = settings
        self._runtime = runtime
        self._observer = observer
        self._executor = executor
        self._llm = llm
        self._logger = logger
        self._print = print_callback
        self._ctx = ContextManager(
            window_size=settings.context_window_steps,
            token_budget=settings.token_budget_limit,
        )

    async def run(self, task: str) -> str:
        """Run the agent loop for a given task. Returns final summary."""
        self._logger.log_task_start(task)
        self._ctx.memory.task_goal = task
        self._ctx.add(user_message(f"Task: {task}"))

        step = 0
        start_time = time.time()
        consecutive_failures = 0
        intent_retry_counts: dict[str, int] = {}
        no_tool_reprompts = 0
        final_summary = ""
        stop_reason = StopReason.MAX_STEPS

        # Auth check
        await self._check_auth()

        self._print(f"\n[Agent] Starting task: {task}\n")

        while step < self._settings.max_steps:
            # Runtime limit
            elapsed = time.time() - start_time
            if elapsed > self._settings.max_runtime_sec:
                stop_reason = StopReason.MAX_RUNTIME
                self._print(f"[Agent] Max runtime reached ({elapsed:.0f}s)")
                break

            # Consecutive failure limit
            if consecutive_failures >= self._settings.max_consecutive_failures:
                stop_reason = StopReason.MAX_FAILURES
                self._print("[Agent] Too many consecutive failures — stopping.")
                break

            step += 1
            self._logger.log_step(step, f"Step {step}")
            self._print(f"\n── Step {step} ──────────────────────────────────────")

            # === OBSERVE (auto at start of each step) ===
            observe_result = await self._executor.execute("observe_page", {})
            if observe_result.success and observe_result.data:
                page_state_text = observe_result.data.get("page_state", "")
                self._ctx.add(user_message(f"[Current page]\n{page_state_text}"))
                self._print(f"[Observe] {self._runtime.page.url}")
                self._print_page_state(page_state_text)

            # === REASON (LLM call) ===
            messages = self._ctx.get_messages(SYSTEM_PROMPT)
            self._print("[LLM] Thinking...")

            model_response: ModelMessage = await self._llm.chat(
                messages=messages,
                tools=TOOL_DEFINITIONS,
                max_tokens=2048,
            )

            if model_response.stop_reason == "error":
                self._print(f"[LLM] Error: {model_response.content}")
                consecutive_failures += 1
                continue

            # Add assistant response to history
            history_entry = self._llm.build_history_entry(model_response)
            self._ctx.add(history_entry)

            # Print assistant reasoning text if any
            if model_response.content:
                self._print(f"[Agent] {model_response.content}")

            # === No tool call: model finished with text or is confused ===
            if not model_response.tool_calls:
                if model_response.stop_reason == "stop":
                    # Model believes task is done (without task_complete tool)
                    self._print("[Agent] Model finished without task_complete call.")
                    # Check if this looks like a final answer
                    if model_response.content and len(model_response.content) > 50:
                        final_summary = model_response.content
                        stop_reason = StopReason.TASK_COMPLETE
                        break
                    # Otherwise reprompt
                no_tool_reprompts += 1
                if no_tool_reprompts >= 3:
                    self._print("[Agent] Model not using tools — asking user for guidance.")
                    self._ctx.add(user_message(
                        "You are not making progress. If you are stuck, call ask_user. "
                        "If the task is done, call task_complete."
                    ))
                    no_tool_reprompts = 0
                else:
                    self._ctx.add(user_message(
                        "Please use a tool to continue. "
                        "Call observe_page to see the current page state."
                    ))
                continue

            no_tool_reprompts = 0

            # === ACT: execute tools (with max_tools_per_turn limit) ===
            tool_calls = model_response.tool_calls[: self._settings.max_tools_per_turn]
            if len(model_response.tool_calls) > self._settings.max_tools_per_turn:
                self._print(
                    f"[Agent] Limiting to {self._settings.max_tools_per_turn} tools per turn "
                    f"(model requested {len(model_response.tool_calls)})."
                )

            page_changed_this_turn = False
            step_failed = False

            for tc in tool_calls:
                self._print(f"[Tool] {tc.name}({self._format_args(tc.arguments)})")
                self._logger.log_tool_call(step, tc.name, tc.arguments)

                result: ToolResult = await self._executor.execute(tc.name, tc.arguments)

                self._logger.log_tool_result(step, tc.name, result.success, result.error, result.page_changed)
                if tc.name == "observe_page" and result.success and result.data:
                    self._print(f"       → ✓ observe_page")
                    self._print_page_state(result.data.get("page_state", ""))
                else:
                    self._print(f"       → {result.to_llm_text()[:300]}")

                # Add tool result to history
                self._ctx.add(
                    tool_result_message(tc.call_id, result.to_llm_text())
                )

                if result.page_changed:
                    page_changed_this_turn = True

                if not result.success:
                    step_failed = True
                    consecutive_failures += 1
                    intent_key = tc.name
                    intent_retry_counts[intent_key] = intent_retry_counts.get(intent_key, 0) + 1
                    self._logger.log_recovery(step, result.error or "", "retry")
                else:
                    consecutive_failures = 0
                    # Reset intent retry on success
                    intent_key = tc.name
                    intent_retry_counts.pop(intent_key, None)

                # task_complete tool → exit loop
                if tc.name == "task_complete" and result.success:
                    final_summary = (result.data or {}).get("summary", "Task completed.")
                    stop_reason = StopReason.TASK_COMPLETE

                    # Final completion gate (patch #12): verify no pending risks
                    pending = self._ctx.memory.pending_risks
                    if pending:
                        self._print(f"[Agent] Pending risks remain: {pending}")
                        self._ctx.add(user_message(
                            f"Before finishing, resolve these pending items: {'; '.join(pending)}"
                        ))
                        stop_reason = StopReason.MAX_STEPS  # keep going
                    else:
                        self._logger.log_final_report(final_summary)
                        break

                # Confirmation result: log it
                if tc.name == "request_confirmation" and result.success:
                    confirmed = (result.data or {}).get("confirmed", False)
                    action = tc.arguments.get("action", "")
                    self._logger.log_confirmation(action, confirmed)
                    if confirmed:
                        self._ctx.log_progress(f"Confirmed: {action}")
                        self._ctx.resolve_pending_risk(action)
                    else:
                        self._print("[Safety] User declined the action.")
                        self._ctx.add_confirmed_constraint(f"User declined: {action}")

            # If task_complete triggered stop, break outer loop
            if stop_reason == StopReason.TASK_COMPLETE:
                break

            # === VERIFY: if page changed, ensure re-observe next turn ===
            if page_changed_this_turn:
                # The next iteration will call observe_page automatically
                self._ctx.add(user_message(
                    "[System] Page changed. Call observe_page first before your next action."
                ))

            # Intent retry limit check
            for intent, count in intent_retry_counts.items():
                if count >= self._settings.max_retries_per_intent:
                    self._print(f"[Agent] Too many retries for '{intent}' — asking user.")
                    self._ctx.add(user_message(
                        f"You have failed '{intent}' {count} times. "
                        "Consider a different approach or call ask_user."
                    ))
                    intent_retry_counts.pop(intent, None)
                    break

        self._logger.log_stop(stop_reason)
        self._print(f"\n[Agent] Stopped: {stop_reason}")

        if final_summary:
            self._print(f"\n{'='*60}")
            self._print("FINAL REPORT:")
            self._print(final_summary)
            self._print('='*60)

        return final_summary or f"Agent stopped: {stop_reason}"

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #

    async def _check_auth(self) -> None:
        """Check auth state and set executor accordingly."""
        is_wall = await self._runtime.is_auth_wall()
        if is_wall:
            self._executor.set_auth_ready(False)
            self._print("[Auth] Login wall detected. Please log in manually.")
        else:
            self._executor.set_auth_ready(True)

    def _format_args(self, args: dict) -> str:
        """Format tool arguments for display, truncating long values."""
        parts = []
        for k, v in args.items():
            v_str = str(v)
            if len(v_str) > 80:
                v_str = v_str[:77] + "..."
            parts.append(f"{k}={v_str!r}")
        return ", ".join(parts)

    def _print_page_state(self, page_state_text: str) -> None:
        """Print the full page state so it's visible in the terminal log."""
        if not page_state_text:
            return
        lines = page_state_text.splitlines()
        # Print metadata lines (URL, Title, Hints, Scroll) directly
        meta_done = False
        elements: list[str] = []
        snippet_lines: list[str] = []
        in_snippet = False
        for line in lines:
            if line.startswith("Interactive elements:"):
                meta_done = True
                continue
            if line.startswith("Page text (snippet):"):
                in_snippet = True
            if in_snippet:
                snippet_lines.append(line)
            elif not meta_done:
                self._print(f"  {line}")
            else:
                if line.strip():
                    elements.append(line)

        if elements:
            self._print(f"  Elements ({len(elements)}):")
            for el_line in elements:
                self._print(f"  {el_line}")
        if snippet_lines:
            self._print(f"  {' '.join(snippet_lines)[:300]}")
