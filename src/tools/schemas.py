"""
Tool JSON schemas for OpenRouter / Claude tool-calling API.
Each tool definition follows the OpenAI function-calling format
(which OpenRouter normalises to for all providers).
"""

TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "observe_page",
            "description": (
                "Capture the current state of the browser page. "
                "Returns the URL, title, interactive elements with their element_id, "
                "and a short text snippet. "
                "Call this at the start of every step and after any action that might change the page. "
                "Use element_id values from this response for click_element and type_text calls."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "include_screenshot": {
                        "type": "boolean",
                        "description": "Set true when the page layout is complex and a visual snapshot would help.",
                        "default": False,
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_element",
            "description": (
                "Click an interactive element on the page using its element_id from the most recent observe_page. "
                "element_id values are only valid until the next observe_page call. "
                "If you get a stale element error, call observe_page first."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "element_id": {
                        "type": "integer",
                        "description": "The element_id from the most recent observe_page response.",
                    }
                },
                "required": ["element_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": (
                "Focus an input field by element_id and type text into it. "
                "element_id must come from the most recent observe_page. "
                "Use submit=true to press Enter after typing (e.g. for search fields)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "element_id": {
                        "type": "integer",
                        "description": "The element_id of the input field from the most recent observe_page.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to type into the field.",
                    },
                    "submit": {
                        "type": "boolean",
                        "description": "Press Enter after typing. Default false.",
                        "default": False,
                    },
                },
                "required": ["element_id", "text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "navigate",
            "description": (
                "Navigate the browser to a URL. "
                "The URL must come from your own reasoning (e.g. from page content, links, or user task). "
                "Do NOT use hardcoded URLs or guesses — only navigate to URLs you have observed or been given."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "Full URL to navigate to (must start with http:// or https://).",
                    }
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Scroll the page up or down to reveal more content.",
            "parameters": {
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "enum": ["up", "down"],
                        "description": "Scroll direction.",
                    },
                    "amount": {
                        "type": "integer",
                        "description": "Number of pixels to scroll. Default 400.",
                        "default": 400,
                    },
                },
                "required": ["direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "wait",
            "description": (
                "Wait for a number of seconds. "
                "Use after navigation or clicks that trigger loading, animations, or dynamic content."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "seconds": {
                        "type": "number",
                        "description": "Seconds to wait. Max 10.",
                    }
                },
                "required": ["seconds"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "extract_text",
            "description": (
                "Extract readable text content from the current page. "
                "Use for reading email bodies, job descriptions, article content, etc. "
                "Returns up to max_chars characters of visible text."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "max_chars": {
                        "type": "integer",
                        "description": "Maximum characters to return. Default 3000, max 6000.",
                        "default": 3000,
                    }
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "ask_user",
            "description": (
                "Ask the user a clarifying question when you are missing critical information "
                "needed to continue. Use sparingly — only when the task cannot proceed without the answer. "
                "Do NOT use this for destructive action confirmation (use request_confirmation instead)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question to ask the user.",
                    }
                },
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_confirmation",
            "description": (
                "REQUIRED before any irreversible or destructive action: "
                "deleting emails/files, sending messages, submitting orders, making payments, applying to jobs. "
                "Describe exactly what will happen and wait for explicit user approval. "
                "The action will NOT be performed until the user confirms."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Short description of the action to perform.",
                    },
                    "preview": {
                        "type": "string",
                        "description": (
                            "Detailed preview of what will happen: "
                            "what, where, how many items, any costs or consequences."
                        ),
                    },
                },
                "required": ["action", "preview"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "task_complete",
            "description": (
                "Call this when the task is fully completed. "
                "Provide a clear summary of what was accomplished, "
                "including key outcomes, items processed, and any pending items."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Final report of what was accomplished.",
                    }
                },
                "required": ["summary"],
            },
        },
    },
]

# Set of tool names that require prior user confirmation (safety gate)
DESTRUCTIVE_TOOLS: set[str] = set()  # enforced via request_confirmation flow in executor

# Tool names that are always allowed even without auth
AUTH_EXEMPT_TOOLS: set[str] = {"observe_page", "ask_user", "wait"}
