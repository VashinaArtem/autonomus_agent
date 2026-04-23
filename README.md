# Autonomous Browser Agent

An AI-powered agent that autonomously controls a browser to complete free-form natural language tasks — booking food, triaging email, filling forms, and more.

## Architecture

```
User Task (text)
      ↓
  Orchestrator  ←──────────────────────────────────────┐
      ↓                                                 │
 observe_page → PageState (element_id map)              │
      ↓                                                 │
  LLM (Claude via OpenRouter)                           │
  → tool call: click / type / navigate / ask_user …    │
      ↓                                                 │
  ToolExecutor                                          │
  ├── Safety gate (auth wall, risk classification)      │
  ├── request_confirmation (destructive actions)        │
  └── ToolResult (success / error / page_changed)  ────┘
```

**No hardcoded selectors. No hardcoded URLs. No predefined step sequences.**

The agent derives all element IDs dynamically at runtime from the browser's accessibility tree.

## Requirements

- Python 3.10+
- [OpenRouter](https://openrouter.ai) API key (uses `anthropic/claude-sonnet-4-6`)

## Setup

```bash
# 1. Clone the repo
git clone <repo-url>
cd autonomus_agent

# 2. Create virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Install Playwright browser
playwright install chromium

# 5. Configure environment
cp .env.example .env
# Edit .env and set OPENROUTER_API_KEY
```

## Running

```bash
source .venv/bin/activate
python main.py
```

The browser opens visibly. Enter your task at the prompt, then watch the agent work.

### Example tasks

```
> Find 3 cheap flights from Moscow to Istanbul next month and tell me the prices
> Go to Gmail and delete all emails from no-reply@linkedin.com
> Search YouTube for "Python async tutorial", open the top result
> Go to hh.ru and find senior Python developer jobs in Saint Petersburg
```

## Configuration (`.env`)

| Variable | Default | Description |
|---|---|---|
| `OPENROUTER_API_KEY` | required | Your OpenRouter API key |
| `LLM_MODEL` | `anthropic/claude-sonnet-4-6` | Model to use |
| `MAX_STEPS` | `40` | Max tool calls before forced stop |
| `MAX_TOKENS_BUDGET` | `80000` | Token budget for context window |
| `HEADLESS` | `false` | Run browser headlessly |
| `BROWSER_PROFILE_DIR` | `./browser_profile` | Persistent browser session directory |
| `REQUEST_TIMEOUT_SECONDS` | `30` | LLM request timeout |

## Safety

- **request_confirmation**: Before any destructive action (delete, send, purchase, submit), the agent pauses and asks your explicit `yes/no` confirmation in the terminal.
- **Auth wall detection**: If the agent hits a login page, it asks you to log in manually and then resumes.
- **Risk classification**: Actions are classified (read / write / destructive) and destructive actions are never executed without confirmation.
- **Idempotency**: Confirmation for the same action is never shown twice in one session.

## Project Structure

```
src/
├── config/
│   └── settings.py         # Pydantic settings loaded from .env
├── browser/
│   ├── runtime.py          # Playwright browser control
│   └── observe.py          # Accessibility tree → PageState
├── tools/
│   ├── schemas.py          # JSON schemas for all tools (10 tools)
│   └── executor.py         # Tool dispatch + safety enforcement
├── llm/
│   └── openrouter_client.py # OpenRouter API client (non-streaming)
├── agent/
│   ├── context_manager.py  # Sliding window + rolling summary
│   └── orchestrator.py     # Main observe→reason→act→verify loop
├── logging/
│   └── trace_logger.py     # JSONL trace with PII redaction
└── ui/
    └── cli.py              # Rich terminal UI
```

## Traces

Every session is logged to `traces/<timestamp>.jsonl`. Each line is a structured JSON event:

```json
{"event": "tool_call", "tool": "click_element", "args": {"element_id": "e12"}, "ts": "..."}
{"event": "tool_result", "tool": "click_element", "success": true, "ts": "..."}
{"event": "step_summary", "step": 4, "tokens_used": 1820, "ts": "..."}
```

PII in URLs, text, and tool arguments is automatically redacted before writing.

## Limitations (MVP)

- Single browser tab only
- No file upload/download
- No CAPTCHA solving
- Sessions requiring 2FA need manual intervention at the login step
