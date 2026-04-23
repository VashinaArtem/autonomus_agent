#!/usr/bin/env python3
"""
Autonomous Browser Agent — entry point.

Usage:
    python main.py "Your task here"
    python main.py  (interactive mode — prompts for task)
"""
from __future__ import annotations

import asyncio
import sys

from src.browser.observe import PageObserver
from src.browser.runtime import BrowserRuntime
from src.agent.context_manager import ContextManager
from src.agent.orchestrator import Orchestrator
from src.config.settings import get_settings
from src.llm.openrouter_client import OpenRouterClient
from src.logging.trace_logger import TraceLogger
from src.tools.executor import ToolExecutor
from src.ui.cli import (
    ask_user_async,
    confirm_action_async,
    print_banner,
    print_final_report,
    print_step,
)


async def main() -> None:
    print_banner()

    settings = get_settings()

    # Get task from CLI arg or interactive prompt
    if len(sys.argv) > 1:
        task = " ".join(sys.argv[1:])
    else:
        task = input("\nEnter your task: ").strip()
        if not task:
            print("No task provided. Exiting.")
            return

    # Setup trace logger
    logger = TraceLogger(settings.traces_path())
    print_step(f"[Trace] Run ID: {logger.run_id}")

    # Setup browser
    runtime = BrowserRuntime(settings)
    await runtime.start()
    print_step("[Browser] Launched (visible Chromium with persistent profile)")

    observer = PageObserver(runtime.page)

    # Setup executor with UI callbacks
    executor = ToolExecutor(
        runtime=runtime,
        observer=observer,
        confirm_callback=confirm_action_async,
        ask_user_callback=ask_user_async,
        auth_ready=True,
    )

    # Setup LLM client
    llm = OpenRouterClient(settings)

    # Setup orchestrator
    orchestrator = Orchestrator(
        settings=settings,
        runtime=runtime,
        observer=observer,
        executor=executor,
        llm=llm,
        logger=logger,
        print_callback=print_step,
    )

    try:
        final_summary = await orchestrator.run(task)
        print_final_report(final_summary)
    except KeyboardInterrupt:
        print_step("\n[Agent] Interrupted by user.")
    finally:
        logger.close()
        await llm.close()
        await runtime.stop()
        print_step("[Browser] Closed.")


if __name__ == "__main__":
    asyncio.run(main())
