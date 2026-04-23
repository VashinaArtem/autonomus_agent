"""
TraceLogger — writes structured JSONL event traces.

Each run gets its own file: traces/<run_id>.jsonl
Records: step events, tool calls, tool results, confirmations, final report.
PII redaction applied before writing (patch #7).
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


# Simple PII patterns for redaction
_PII_PATTERNS = [
    (re.compile(r"[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+"), "<email>"),
    (re.compile(r"\+?[\d\s\-\(\)]{10,15}"), "<phone>"),
    (re.compile(r"\b\d{4}[\s\-]?\d{4}[\s\-]?\d{4}[\s\-]?\d{4}\b"), "<card>"),
]


def _redact(text: str) -> str:
    for pattern, replacement in _PII_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _safe_value(v: Any) -> Any:
    if isinstance(v, str):
        return _redact(v)
    if isinstance(v, dict):
        return {k: _safe_value(val) for k, val in v.items()}
    if isinstance(v, list):
        return [_safe_value(i) for i in v]
    return v


class TraceLogger:
    def __init__(self, traces_dir: str | Path, run_id: str | None = None) -> None:
        self.run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        path = Path(traces_dir)
        path.mkdir(parents=True, exist_ok=True)
        self._file = open(path / f"{self.run_id}.jsonl", "w", encoding="utf-8")

    def _write(self, event_type: str, data: dict) -> None:
        record = {
            "ts": time.time(),
            "run_id": self.run_id,
            "event": event_type,
            **_safe_value(data),
        }
        self._file.write(json.dumps(record, ensure_ascii=False) + "\n")
        self._file.flush()

    def log_task_start(self, task: str) -> None:
        self._write("task_start", {"task": task})

    def log_step(self, step_id: int, intent: str) -> None:
        self._write("step", {"step_id": step_id, "intent": intent})

    def log_tool_call(self, step_id: int, tool_name: str, args: dict) -> None:
        self._write("tool_call", {
            "step_id": step_id,
            "tool": tool_name,
            "args_redacted": _safe_value(args),
        })

    def log_tool_result(self, step_id: int, tool_name: str, success: bool, error: str | None, page_changed: bool) -> None:
        self._write("tool_result", {
            "step_id": step_id,
            "tool": tool_name,
            "success": success,
            "error": error,
            "page_changed": page_changed,
        })

    def log_confirmation(self, action: str, confirmed: bool) -> None:
        self._write("confirmation", {
            "action": _redact(action),
            "confirmed": confirmed,
        })

    def log_verify(self, step_id: int, expected: str, verified: bool, evidence: str) -> None:
        self._write("verify", {
            "step_id": step_id,
            "expected": expected,
            "verified": verified,
            "evidence": _redact(evidence),
        })

    def log_recovery(self, step_id: int, reason: str, strategy: str) -> None:
        self._write("recovery", {
            "step_id": step_id,
            "reason": reason,
            "strategy": strategy,
        })

    def log_final_report(self, summary: str) -> None:
        self._write("final_report", {"summary": _redact(summary)})

    def log_stop(self, reason: str) -> None:
        self._write("stop", {"reason": reason})

    def close(self) -> None:
        self._file.close()
