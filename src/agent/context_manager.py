"""
ContextManager — keeps conversation history within token budget.

Strategy:
- Full messages kept for last WINDOW_SIZE steps.
- Older messages summarised into a rolling summary injected into system prompt.
- Token budget estimated by character count (1 token ≈ 4 chars).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentMemory:
    task_goal: str = ""
    confirmed_constraints: list[str] = field(default_factory=list)
    progress_log: list[str] = field(default_factory=list)
    pending_risks: list[str] = field(default_factory=list)

    def summary_text(self) -> str:
        parts = [f"Goal: {self.task_goal}"]
        if self.confirmed_constraints:
            parts.append("Confirmed: " + "; ".join(self.confirmed_constraints))
        if self.progress_log:
            parts.append("Done: " + " → ".join(self.progress_log[-5:]))
        if self.pending_risks:
            parts.append("Pending risks: " + "; ".join(self.pending_risks))
        return "\n".join(parts)


class ContextManager:
    CHARS_PER_TOKEN = 4

    def __init__(self, window_size: int = 10, token_budget: int = 80_000) -> None:
        self._window_size = window_size
        self._token_budget = token_budget
        self._full_history: list[dict] = []
        self._rolling_summary: str = ""
        self.memory = AgentMemory()

    def add(self, message: dict) -> None:
        self._full_history.append(message)
        self._maybe_compress()

    def get_messages(self, system_prompt: str) -> list[dict]:
        """Return messages to send to LLM, respecting budget."""
        msgs: list[dict] = [{"role": "system", "content": system_prompt}]

        if self._rolling_summary:
            msgs.append({
                "role": "system",
                "content": f"[Prior context summary]\n{self._rolling_summary}",
            })

        # Memory block
        mem = self.memory.summary_text()
        if mem:
            msgs.append({"role": "system", "content": f"[Agent memory]\n{mem}"})

        # Recent messages (sliding window)
        recent = self._full_history[-self._window_size * 2:]
        msgs.extend(recent)

        # Budget enforcement: if too large, trim oldest non-system messages
        while self._estimate_tokens(msgs) > self._token_budget and len(msgs) > 4:
            # Remove oldest non-system message
            for i, m in enumerate(msgs):
                if m["role"] not in ("system",):
                    msgs.pop(i)
                    break

        return msgs

    def _estimate_tokens(self, msgs: list[dict]) -> int:
        total = sum(len(str(m.get("content") or "")) for m in msgs)
        return total // self.CHARS_PER_TOKEN

    def _maybe_compress(self) -> None:
        """Summarise messages older than the window."""
        if len(self._full_history) <= self._window_size * 2:
            return

        to_summarise = self._full_history[: -self._window_size * 2]
        self._full_history = self._full_history[-self._window_size * 2:]

        # Build a simple text summary of the summarised block
        lines = []
        for m in to_summarise:
            role = m.get("role", "")
            content = str(m.get("content") or "")[:200]
            if content:
                lines.append(f"[{role}] {content}")

        new_summary = "\n".join(lines[-30:])  # keep last 30 lines of summary
        if self._rolling_summary:
            combined = self._rolling_summary + "\n" + new_summary
            # Keep rolling summary bounded
            self._rolling_summary = combined[-3000:]
        else:
            self._rolling_summary = new_summary

    def log_progress(self, step: str) -> None:
        self.memory.progress_log.append(step)

    def add_confirmed_constraint(self, constraint: str) -> None:
        self.memory.confirmed_constraints.append(constraint)

    def add_pending_risk(self, risk: str) -> None:
        if risk not in self.memory.pending_risks:
            self.memory.pending_risks.append(risk)

    def resolve_pending_risk(self, risk: str) -> None:
        self.memory.pending_risks = [r for r in self.memory.pending_risks if r != risk]
