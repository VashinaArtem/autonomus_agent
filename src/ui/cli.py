"""
CLI — terminal interface for the autonomous agent.

Responsibilities:
- Accept task from command line or interactive input.
- Display step-by-step tool calls and results using Rich.
- Handle ask_user and request_confirmation prompts (async-safe via asyncio.Queue).
- Show final report.
"""
from __future__ import annotations

import asyncio
from typing import Awaitable

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.text import Text


console = Console()


def print_step(text: str) -> None:
    """Print a plain agent log line."""
    console.print(text)


async def ask_user_async(question: str) -> str:
    """
    Prompt the user for input in an async-safe way.
    Runs blocking input in a thread executor to avoid blocking event loop.
    """
    console.print()
    console.print(Panel(
        f"[bold yellow]❓ Agent needs information:[/]\n\n{question}",
        border_style="yellow",
    ))
    loop = asyncio.get_event_loop()
    answer = await loop.run_in_executor(
        None, lambda: Prompt.ask("[yellow]Your answer[/]")
    )
    console.print()
    return answer


async def confirm_action_async(action: str, preview: str) -> bool:
    """
    Ask user to confirm a destructive/irreversible action.
    Returns True if confirmed, False if declined.
    """
    console.print()
    console.print(Panel(
        f"[bold red]🔒 CONFIRMATION REQUIRED[/]\n\n"
        f"[bold]Action:[/] {action}\n\n"
        f"[bold]Details:[/]\n{preview}",
        border_style="red",
        title="[red]Safety Gate[/]",
    ))
    loop = asyncio.get_event_loop()
    confirmed = await loop.run_in_executor(
        None,
        lambda: Confirm.ask("[red]Proceed?[/]", default=False),
    )
    if confirmed:
        console.print("[green]✓ Confirmed[/]\n")
    else:
        console.print("[yellow]✗ Declined[/]\n")
    return confirmed


def print_banner() -> None:
    console.print(Panel(
        "[bold cyan]Autonomous Browser Agent[/]\n"
        "Powered by Claude via OpenRouter · Playwright browser automation",
        border_style="cyan",
    ))


def print_final_report(summary: str) -> None:
    console.print()
    console.print(Panel(
        summary,
        title="[bold green]✅ Final Report[/]",
        border_style="green",
    ))
