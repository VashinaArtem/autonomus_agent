"""
PageObserver — builds a compact PageState from the current browser page.

Key design decisions:
- Uses direct DOM querying as the primary method (more reliable than
  accessibility.snapshot() for complex React SPAs like hh.ru where ARIA trees
  are often incomplete or duplicated).
- Injects stable `data-agent-id` attributes so elements can be re-located by
  a simple CSS attribute selector — no fuzzy name matching required.
- Viewport-first ordering: elements visible in the current scroll position
  come first, so the LLM always sees content relevant to where the page is
  scrolled to.
- Assigns runtime element_id integers; mapping resets on each observe() call.
- Full HTML is never sent to the LLM.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from playwright.async_api import Page


@dataclass
class PageElement:
    element_id: int
    role: str
    name: str
    tag: str = ""
    visible: bool = True
    enabled: bool = True
    placeholder: str = ""
    value: str = ""


@dataclass
class PageState:
    url: str
    title: str
    elements: list[PageElement] = field(default_factory=list)
    hints: list[str] = field(default_factory=list)
    scroll_y: int = 0
    page_text_snippet: str = ""

    def to_llm_text(self) -> str:
        """Compact text representation sent to LLM."""
        lines = [
            f"URL: {self.url}",
            f"Title: {self.title}",
        ]
        if self.hints:
            lines.append(f"Hints: {', '.join(self.hints)}")
        lines.append(f"Scroll: {self.scroll_y}px")
        lines.append("")
        lines.append("Interactive elements:")
        for el in self.elements:
            parts = [f"[{el.element_id}]", f"<{el.role}>", f'"{el.name}"']
            if el.placeholder:
                parts.append(f"placeholder='{el.placeholder}'")
            if not el.enabled:
                parts.append("(disabled)")
            lines.append("  " + " ".join(parts))
        if self.page_text_snippet:
            lines.append("")
            lines.append(f"Page text (snippet): {self.page_text_snippet[:500]}")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "url": self.url,
            "title": self.title,
            "elements": [
                {
                    "id": el.element_id,
                    "role": el.role,
                    "name": el.name,
                    "visible": el.visible,
                    "enabled": el.enabled,
                }
                for el in self.elements
            ],
            "hints": self.hints,
            "scroll_y": self.scroll_y,
        }


class PageObserver:
    """
    Extracts a compact PageState and maintains element_id -> Playwright Locator mapping.
    The mapping is reset on every new observe() call.
    """

    # Max elements to include per observation (viewport-visible come first)
    MAX_ELEMENTS = 80

    # CSS selector for interactive elements — intentionally broad so we catch
    # hh.ru vacancy links, buttons, form inputs, and rich-text editors
    # (contenteditable divs used by React-based cover letter fields).
    _SELECTOR = (
        "a[href]:not([aria-hidden='true']), "
        "button:not([aria-hidden='true']), "
        "input:not([type='hidden']), "
        "select, "
        "textarea, "
        "[contenteditable='true'], "
        "[role='button']:not([aria-hidden='true']), "
        "[role='link']:not([aria-hidden='true']), "
        "[role='menuitem'], "
        "[role='tab'], "
        "[role='option'], "
        "[role='combobox']"
    )

    def __init__(self, page: Page) -> None:
        self._page = page
        self._element_map: dict[int, Any] = {}
        self._next_id: int = 1

    def _reset(self) -> None:
        self._element_map = {}
        self._next_id = 1

    async def observe(self, include_text_snippet: bool = True) -> PageState:
        self._reset()

        url = self._page.url
        try:
            title = await self._page.title()
        except Exception:
            title = ""

        hints = await self._build_hints()
        scroll_y = await self._get_scroll_y()
        elements = await self._extract_elements()

        snippet = ""
        if include_text_snippet:
            snippet = await self._get_text_snippet()

        return PageState(
            url=url,
            title=title,
            elements=elements,
            hints=hints,
            scroll_y=scroll_y,
            page_text_snippet=snippet,
        )

    async def get_handle(self, element_id: int):
        """Return the Playwright Locator for a given element_id."""
        return self._element_map.get(element_id)

    # ------------------------------------------------------------------ #
    # Internal helpers
    # ------------------------------------------------------------------ #

    async def _build_hints(self) -> list[str]:
        hints = []
        try:
            modal_count = await self._page.locator(
                '[role="dialog"], [role="alertdialog"], .modal, .popup, [aria-modal="true"]'
            ).count()
            hints.append(f"modal_open:{modal_count > 0}".lower())
        except Exception:
            hints.append("modal_open:unknown")

        try:
            spinner = await self._page.locator(
                '[aria-label*="loading" i], [class*="spinner" i], [class*="loader" i]'
            ).count()
            hints.append(f"network_busy:{spinner > 0}".lower())
        except Exception:
            hints.append("network_busy:unknown")

        return hints

    async def _get_scroll_y(self) -> int:
        try:
            return await self._page.evaluate("() => window.scrollY")
        except Exception:
            return 0

    async def _extract_elements(self) -> list[PageElement]:
        """
        Query the DOM directly for interactive elements, inject stable
        data-agent-id attributes, and return them viewport-first.

        This bypasses accessibility.snapshot() which is unreliable for React
        SPAs (hh.ru, Gmail, etc.) where ARIA names are often empty or missing.
        """
        try:
            elements_info: list[dict] = await self._page.evaluate(
                """(selector) => {
                    const vh = window.innerHeight;
                    const seqKey = '__pgObsSeq';
                    if (!window[seqKey]) window[seqKey] = 1;

                    const result = [];
                    const roleMap = {
                        a: 'link',
                        button: 'button',
                        select: 'combobox',
                        textarea: 'textbox',
                    };

                    for (const el of document.querySelectorAll(selector)) {
                        // Skip elements with zero size or hidden by CSS
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0 && rect.height === 0) continue;
                        const cs = window.getComputedStyle(el);
                        if (cs.visibility === 'hidden' || cs.display === 'none') continue;

                        // Assign a stable agent-id to allow CSS re-location later
                        if (!el.dataset.agentId) {
                            el.dataset.agentId = String(window[seqKey]++);
                        }

                        const tag = el.tagName.toLowerCase();
                        const inViewport = rect.bottom >= -20 && rect.top <= vh + 20;

                        // Build a human-readable name for the element.
                        // For contenteditable divs (rich-text editors like cover letter
                        // fields on hh.ru) the placeholder is set via data-placeholder
                        // or aria-placeholder, not the standard placeholder attribute.
                        let name = (
                            el.getAttribute('aria-label') ||
                            el.getAttribute('aria-placeholder') ||
                            el.getAttribute('data-placeholder') ||
                            el.getAttribute('title') ||
                            (tag === 'input' || tag === 'textarea' ? el.placeholder : null) ||
                            el.textContent ||
                            el.getAttribute('value') ||
                            (el.isContentEditable ? 'Текстовый редактор' : '')
                        ).trim().replace(/\\s+/g, ' ').slice(0, 120);

                        if (!name) continue;

                        const inputType = el.type || '';
                        let role;
                        if (tag === 'input') {
                            if (inputType === 'checkbox') role = 'checkbox';
                            else if (inputType === 'radio') role = 'radio';
                            else if (inputType === 'submit' || inputType === 'button') role = 'button';
                            else role = 'textbox';
                        } else {
                            role = roleMap[tag] || el.getAttribute('role') || 'interactive';
                        }

                        result.push({
                            agentId: el.dataset.agentId,
                            name,
                            role,
                            tag,
                            inViewport,
                            placeholder: el.placeholder || '',
                            disabled: el.disabled || false,
                        });
                    }
                    return result;
                }""",
                self._SELECTOR,
            )
        except Exception:
            return []

        # Deduplicate by (role, trimmed-name-prefix) — keep first occurrence
        seen: set[tuple] = set()
        viewport_els: list[PageElement] = []
        other_els: list[PageElement] = []

        for info in elements_info:
            name = (info.get("name") or "").strip()
            if not name:
                continue

            key = (info.get("role", ""), name[:60])
            if key in seen:
                continue
            seen.add(key)

            eid = self._next_id
            self._next_id += 1

            # Locate via injected data-agent-id — always stable within this page load
            locator = self._page.locator(f'[data-agent-id="{info["agentId"]}"]')
            self._element_map[eid] = locator

            el = PageElement(
                element_id=eid,
                role=info["role"],
                name=name,
                tag=info.get("tag", ""),
                visible=True,
                enabled=not info.get("disabled", False),
                placeholder=info.get("placeholder", ""),
            )

            if info.get("inViewport"):
                viewport_els.append(el)
            else:
                other_els.append(el)

        # Viewport-visible elements first, then the rest; cap to MAX_ELEMENTS
        return (viewport_els + other_els)[: self.MAX_ELEMENTS]

    async def _get_text_snippet(self, max_chars: int = 800) -> str:
        try:
            # innerText returns only rendered visible text — excludes <script>,
            # <style>, hidden, and display:none content.
            text = await self._page.evaluate(
                "(max) => (document.body.innerText || '').slice(0, max)",
                max_chars,
            )
            return text
        except Exception:
            return ""
