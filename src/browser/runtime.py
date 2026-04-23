"""
BrowserRuntime — wraps Playwright persistent context.
Provides low-level browser actions used by ToolExecutor.
"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING

from playwright.async_api import (
    async_playwright,
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeout,
)

if TYPE_CHECKING:
    from src.config.settings import Settings


class BrowserRuntime:
    def __init__(self, settings: "Settings") -> None:
        self._settings = settings
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #

    async def start(self) -> None:
        user_data_dir = str(self._settings.user_data_path())
        self._playwright = await async_playwright().start()
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=user_data_dir,
            headless=self._settings.headless,
            viewport={"width": 1440, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        # Re-use existing page or open a new one
        pages = self._context.pages
        self._page = pages[0] if pages else await self._context.new_page()

        # Listen for new pages (popups) and bring them into focus automatically
        self._context.on("page", self._on_new_page)

    async def stop(self) -> None:
        if self._context:
            await self._context.close()
        if self._playwright:
            await self._playwright.stop()

    async def _on_new_page(self, page: Page) -> None:
        """
        When a new tab or popup opens, close it immediately and stay on the
        current page.  hh.ru opens external ads and partner pages in new tabs
        (e.g. Yandex School banners) that would otherwise hijack the agent.
        """
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=3000)
        except Exception:
            pass
        try:
            await page.close()
        except Exception:
            pass

    # ------------------------------------------------------------------ #
    # Page property (always the active page)
    # ------------------------------------------------------------------ #

    @property
    def page(self) -> Page:
        if self._page is None:
            raise RuntimeError("BrowserRuntime not started")
        return self._page

    # ------------------------------------------------------------------ #
    # Basic actions (used by ToolExecutor, not called directly by LLM)
    # ------------------------------------------------------------------ #

    async def navigate(self, url: str, timeout_ms: int = 30_000) -> bool:
        try:
            await self.page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            return True
        except PlaywrightTimeout:
            return False

    async def click_by_handle(self, element_handle, timeout_ms: int = 10_000) -> bool:
        try:
            await element_handle.scroll_into_view_if_needed(timeout=timeout_ms)
            await element_handle.click(timeout=timeout_ms)
            return True
        except (PlaywrightTimeout, Exception):
            return False

    async def type_text(
        self,
        element_handle,
        text: str,
        clear_first: bool = True,
        timeout_ms: int = 10_000,
    ) -> bool:
        try:
            await element_handle.scroll_into_view_if_needed(timeout=timeout_ms)
            # Always click first to ensure the element is focused.
            # Some React-managed fields don't accept fill() without prior focus.
            await element_handle.click(timeout=timeout_ms)

            is_contenteditable = await element_handle.evaluate(
                "el => el.isContentEditable"
            )

            if is_contenteditable:
                # contenteditable divs (rich-text editors, e.g. hh.ru cover letter)
                # don't respond to fill() — use real keystrokes so React's synthetic
                # event system picks up the changes and updates component state.
                if clear_first:
                    await element_handle.press("Control+a")
                await element_handle.press_sequentially(text, delay=20)
            else:
                if clear_first:
                    # fill() atomically clears and sets the value; works for
                    # <input> and <textarea> elements.
                    await element_handle.fill(text, timeout=timeout_ms)
                else:
                    try:
                        await element_handle.type(text, delay=30)
                    except Exception:
                        await element_handle.press_sequentially(text, delay=30)
            return True
        except (PlaywrightTimeout, Exception):
            return False

    async def scroll(self, direction: str, amount: int = 300) -> bool:
        try:
            delta = amount if direction == "down" else -amount
            await self.page.mouse.wheel(0, delta)
            return True
        except Exception:
            return False

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def extract_page_text(self, max_chars: int = 4000) -> str:
        try:
            # innerText returns rendered, visible text only — excludes <script>,
            # <style>, hidden, and display:none content.
            text = await self.page.evaluate(
                "(max) => (document.body.innerText || '').slice(0, max)",
                max_chars,
            )
            return text
        except Exception:
            return ""

    async def get_current_url(self) -> str:
        return self.page.url

    async def get_title(self) -> str:
        try:
            return await self.page.title()
        except Exception:
            return ""

    async def take_screenshot(self) -> bytes:
        return await self.page.screenshot(type="jpeg", quality=60)

    async def wait_for_load(self, timeout_ms: int = 5_000) -> None:
        try:
            await self.page.wait_for_load_state("networkidle", timeout=timeout_ms)
        except PlaywrightTimeout:
            pass

    # ------------------------------------------------------------------ #
    # Auth-ready detection (patch #8)
    # ------------------------------------------------------------------ #

    async def is_auth_wall(self) -> bool:
        """
        Heuristic: detect common login wall signals on the current page.
        Returns True if the page looks like a login/auth wall.
        """
        url = self.page.url.lower()
        title = (await self.get_title()).lower()

        auth_signals = ["login", "signin", "sign-in", "auth", "password", "войти", "вход"]
        if any(s in url for s in auth_signals):
            return True
        if any(s in title for s in auth_signals):
            return True

        # Check for prominent password input with no other user-content indicators
        try:
            pw_inputs = await self.page.locator('input[type="password"]').count()
            if pw_inputs > 0:
                return True
        except Exception:
            pass

        return False
