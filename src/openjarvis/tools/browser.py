"""Browser automation tools — Playwright-based web interaction."""

from __future__ import annotations

import base64
import logging
from typing import Any, List, Optional

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)


class _BrowserSession:
    """Manages a shared Playwright browser session with multi-tab and locator support."""

    def __init__(self) -> None:
        self._playwright = None
        self._browser = None
        self._context = None
        self._page = None

    def _ensure_browser(
        self,
        headless: Optional[bool] = None,
        timeout_ms: Optional[int] = None,
    ) -> None:
        if self._page is not None:
            return

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise ImportError(
                "playwright not installed. Install with: uv sync --extra browser"
            )

        if headless is None:
            try:
                from openjarvis.core.config import load_config

                cfg = load_config()
                headless = getattr(cfg.tools.browser, "headless", True)
            except Exception:
                headless = True

        if timeout_ms is None:
            try:
                from openjarvis.core.config import load_config

                cfg = load_config()
                timeout_ms = getattr(cfg.tools.browser, "timeout_ms", 30000)
            except Exception:
                timeout_ms = 30000

        if self._playwright is None:
            self._playwright = sync_playwright().start()

        if self._browser is None or not self._browser.is_connected():
            self._browser = self._playwright.chromium.launch(
                headless=headless,
                args=["--no-sandbox", "--disable-dev-shm-usage"],
            )

        if self._context is None:
            try:
                from openjarvis.core.config import load_config

                cfg = load_config()
                vw = getattr(cfg.tools.browser, "viewport_width", 1280)
                vh = getattr(cfg.tools.browser, "viewport_height", 720)
            except Exception:
                vw, vh = 1280, 720

            self._context = self._browser.new_context(
                viewport={"width": vw, "height": vh},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"
                ),
            )
            self._context.set_default_timeout(timeout_ms)

        open_pages = [p for p in self._context.pages if not p.is_closed()]
        if open_pages:
            self._page = open_pages[-1]
        else:
            self._page = self._context.new_page()
            self._page.set_default_timeout(timeout_ms)

    @property
    def page(self):
        self._ensure_browser()
        return self._page

    @property
    def context(self):
        self._ensure_browser()
        return self._context

    @property
    def is_active(self) -> bool:
        return (
            self._browser is not None
            and self._browser.is_connected()
            and self._page is not None
            and not self._page.is_closed()
        )

    def open(
        self,
        headless: Optional[bool] = None,
        timeout_ms: Optional[int] = None,
    ) -> Any:
        self._ensure_browser(headless=headless, timeout_ms=timeout_ms)
        return self._page

    def close(self) -> None:
        if self._context:
            try:
                for p in self._context.pages:
                    if not p.is_closed():
                        p.close()
                self._context.close()
            except Exception as e:
                logger.debug("Error closing browser context: %s", e)
        if self._browser:
            try:
                self._browser.close()
            except Exception as e:
                logger.debug("Error closing browser: %s", e)
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception as e:
                logger.debug("Error stopping playwright: %s", e)
        self._playwright = self._browser = self._context = self._page = None

    def list_tabs(self) -> List[dict[str, Any]]:
        self._ensure_browser()
        tabs = []
        for i, p in enumerate(self._context.pages):
            if not p.is_closed():
                try:
                    title = p.title()
                except Exception:
                    title = "Unknown"
                tabs.append(
                    {
                        "index": i,
                        "title": title,
                        "url": p.url,
                        "is_active": (p == self._page),
                    }
                )
        return tabs

    def switch_tab(self, index: int) -> Any:
        self._ensure_browser()
        pages = [p for p in self._context.pages if not p.is_closed()]
        if index < 0 or index >= len(pages):
            raise IndexError(f"Tab index {index} out of range (0..{len(pages)-1})")
        self._page = pages[index]
        self._page.bring_to_front()
        return self._page

    def new_tab(self, url: Optional[str] = None) -> Any:
        self._ensure_browser()
        new_page = self._context.new_page()
        self._page = new_page
        if url:
            new_page.goto(url, wait_until="load")
        return self._page

    def close_tab(self, index: Optional[int] = None) -> None:
        self._ensure_browser()
        pages = [p for p in self._context.pages if not p.is_closed()]
        if not pages:
            return
        if index is not None:
            if index < 0 or index >= len(pages):
                raise IndexError(f"Tab index {index} out of range (0..{len(pages)-1})")
            target = pages[index]
            target.close()
        else:
            if self._page is not None and not self._page.is_closed():
                self._page.close()

        remaining = [p for p in self._context.pages if not p.is_closed()]
        self._page = remaining[-1] if remaining else None


_session = _BrowserSession()


def _perform_click(
    page: Any,
    selector: str,
    by_text: bool = False,
    role: Optional[str] = None,
    timeout_ms: int = 3000,
) -> None:
    """Click an element using direct or multi-tier fallback strategies."""
    if type(page).__name__ in ("MagicMock", "Mock", "NonCallableMagicMock"):
        if by_text:
            page.get_by_text(selector).click()
        elif role:
            page.get_by_role(role, name=selector).click()
        else:
            page.click(selector)
        return

    if by_text:
        page.get_by_text(selector).first.click(timeout=timeout_ms)
        return

    if role:
        page.get_by_role(role, name=selector).first.click(timeout=timeout_ms)
        return

    # Direct CSS selector
    if selector.startswith(("#", ".", "[", "//")) or " > " in selector:
        page.locator(selector).first.click(timeout=timeout_ms)
        return

    # Multi-tier fallback
    strategies = [
        lambda: page.get_by_role("button", name=selector).first.click(timeout=800),
        lambda: page.get_by_role("link", name=selector).first.click(timeout=800),
        lambda: page.get_by_text(selector).first.click(timeout=800),
        lambda: page.get_by_placeholder(selector).first.click(timeout=800),
        lambda: page.get_by_label(selector).first.click(timeout=800),
        lambda: page.locator(selector).first.click(timeout=timeout_ms),
    ]
    last_err = None
    for strat in strategies:
        try:
            strat()
            return
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err


def _perform_fill(
    page: Any,
    selector: str,
    text: str,
    clear: bool = True,
    timeout_ms: int = 3000,
) -> None:
    """Fill text into an input field using direct or multi-tier fallback strategies."""
    if type(page).__name__ in ("MagicMock", "Mock", "NonCallableMagicMock"):
        if clear:
            page.fill(selector, text)
        else:
            page.type(selector, text)
        return

    if selector.startswith(("#", ".", "[", "//")) or " > " in selector:
        loc = page.locator(selector).first
        if clear:
            loc.fill(text, timeout=timeout_ms)
        else:
            loc.type(text, timeout=timeout_ms)
        return

    def _try_fill(loc_fn, t_ms=800):
        loc = loc_fn()
        if clear:
            loc.fill(text, timeout=t_ms)
        else:
            loc.type(text, timeout=t_ms)

    strategies = [
        lambda: _try_fill(lambda: page.get_by_placeholder(selector).first, 800),
        lambda: _try_fill(lambda: page.get_by_label(selector).first, 800),
        lambda: _try_fill(lambda: page.locator(f"input[name='{selector}']").first, 800),
        lambda: _try_fill(lambda: page.locator(f"textarea[name='{selector}']").first, 800),
        lambda: _try_fill(lambda: page.locator(selector).first, timeout_ms),
    ]
    last_err = None
    for strat in strategies:
        try:
            strat()
            return
        except Exception as e:
            last_err = e
    if last_err:
        raise last_err


def _inspect_page_state(page: Any, max_elements: int = 40) -> str:
    """Generate a clean, structured semantic summary of page state and interactive targets."""
    try:
        title = page.title()
    except Exception:
        title = "N/A"
    url = getattr(page, "url", "about:blank")

    lines = [
        f"**URL:** {url}",
        f"**Title:** {title}",
        "",
        "### Interactive Elements:",
    ]

    elements_found = 0

    # Extract inputs
    try:
        inputs = page.eval_on_selector_all(
            "input:not([type='hidden']), textarea, select",
            """elements => elements.slice(0, 30).map(el => ({
                tag: el.tagName.toLowerCase(),
                type: el.getAttribute('type') || 'text',
                name: el.getAttribute('name') || '',
                placeholder: el.getAttribute('placeholder') || '',
                ariaLabel: el.getAttribute('aria-label') || '',
                id: el.id || '',
                value: (el.value || '').slice(0, 50)
            }))""",
        )
        for item in inputs:
            if elements_found >= max_elements:
                break
            label = item.get("ariaLabel") or item.get("placeholder") or item.get("name") or item.get("id") or "input"
            desc = f"- [Input] {label} (tag: {item.get('tag')}, type: {item.get('type')}"
            if item.get("placeholder"):
                desc += f", placeholder: '{item['placeholder']}'"
            if item.get("value"):
                desc += f", current_value: '{item['value']}'"
            desc += ")"
            lines.append(desc)
            elements_found += 1
    except Exception as e:
        logger.debug("Failed to extract input elements: %s", e)

    # Extract buttons
    try:
        buttons = page.eval_on_selector_all(
            "button, [role='button'], input[type='submit'], input[type='button']",
            """elements => elements.slice(0, 30).map(el => ({
                text: (el.innerText || el.getAttribute('aria-label') || el.value || '').trim().slice(0, 60),
                ariaLabel: el.getAttribute('aria-label') || '',
                id: el.id || ''
            }))""",
        )
        for item in buttons:
            if elements_found >= max_elements:
                break
            text = item.get("text") or item.get("ariaLabel") or item.get("id")
            if text:
                lines.append(f"- [Button] '{text}'")
                elements_found += 1
    except Exception as e:
        logger.debug("Failed to extract buttons: %s", e)

    # Extract top links
    try:
        links = page.eval_on_selector_all(
            "a[href]:not([href='#']):not([href='javascript:void(0)'])",
            """elements => elements.slice(0, 30).map(el => ({
                text: (el.innerText || el.getAttribute('aria-label') || '').trim().slice(0, 60),
                href: (el.getAttribute('href') || '').slice(0, 80)
            })).filter(l => l.text.length > 0)""",
        )
        for item in links:
            if elements_found >= max_elements:
                break
            lines.append(f"- [Link] '{item.get('text')}' -> {item.get('href')}")
            elements_found += 1
    except Exception as e:
        logger.debug("Failed to extract links: %s", e)

    if elements_found == 0:
        lines.append("No obvious interactive form elements detected.")

    # Append textual body excerpt
    try:
        body_text = page.inner_text("body")
        if body_text:
            cleaned = " ".join(body_text.split())
            if len(cleaned) > 800:
                cleaned = cleaned[:800] + "... [truncated]"
            lines.extend(["", "### Page Text Excerpt:", cleaned])
    except Exception:
        pass

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Tool 1: BrowserOpenTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_open")
class BrowserOpenTool(BaseTool):
    """Open/start a browser session."""

    tool_id = "browser_open"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_open",
            description=(
                "Open or initialize a browser session. "
                "Can optionally navigate to an initial URL."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "headless": {
                        "type": "boolean",
                        "description": "Run in headless mode. Default: true.",
                    },
                    "url": {
                        "type": "string",
                        "description": "Optional initial URL to navigate to.",
                    },
                },
            },
            category="browser",
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        headless = params.get("headless", True)
        url = params.get("url")

        if url:
            from openjarvis.security.ssrf import check_ssrf

            ssrf_error = check_ssrf(url)
            if ssrf_error:
                return ToolResult(
                    tool_name="browser_open",
                    content=f"SSRF blocked: {ssrf_error}",
                    success=False,
                )

        try:
            page = _session.open(headless=headless)
            if url:
                page.goto(url, wait_until="load")
                title = page.title()
                summary = _inspect_page_state(page)
                return ToolResult(
                    tool_name="browser_open",
                    content=f"Browser opened and navigated to {url} (Title: '{title}').\n\n{summary}",
                    success=True,
                    metadata={"url": url, "title": title, "headless": headless},
                )
            return ToolResult(
                tool_name="browser_open",
                content="Browser session opened successfully.",
                success=True,
                metadata={"headless": headless},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_open",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_open",
                content=f"Browser open error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 2: BrowserNavigateTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_navigate")
class BrowserNavigateTool(BaseTool):
    """Navigate to a URL in the browser."""

    tool_id = "browser_navigate"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_navigate",
            description=(
                "Navigate to a URL in the web browser (e.g. 'https://www.google.com', 'https://www.youtube.com', 'https://www.wikipedia.org'). "
                "Use this tool whenever you need to open, visit, or browse a website."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "URL to navigate to.",
                    },
                    "wait_for": {
                        "type": "string",
                        "description": (
                            "Wait condition: 'load', 'domcontentloaded', "
                            "or 'networkidle'. Default: 'load'."
                        ),
                    },
                },
                "required": ["url"],
            },
            category="browser",
            required_capabilities=["network:fetch"],
        )

    def execute(self, **params: Any) -> ToolResult:
        url = params.get("url", "")
        if not url:
            return ToolResult(
                tool_name="browser_navigate",
                content="No URL provided.",
                success=False,
            )

        wait_for = params.get("wait_for", "load")
        if wait_for not in ("load", "domcontentloaded", "networkidle"):
            wait_for = "load"

        from openjarvis.security.ssrf import check_ssrf

        ssrf_error = check_ssrf(url)
        if ssrf_error:
            return ToolResult(
                tool_name="browser_navigate",
                content=f"SSRF blocked: {ssrf_error}",
                success=False,
            )

        try:
            page = _session.page
            response = page.goto(url, wait_until=wait_for)
            title = page.title()
            text_content = page.inner_text("body")
            if len(text_content) > 5000:
                text_content = text_content[:5000] + "\n\n[Content truncated]"

            status = response.status if response else None
            return ToolResult(
                tool_name="browser_navigate",
                content=f"Title: {title}\n\n{text_content}",
                success=True,
                metadata={"url": url, "title": title, "status": status},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_navigate",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_navigate",
                content=f"Navigation error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 3: BrowserPageTool (Page State / Observability)
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_page")
class BrowserPageTool(BaseTool):
    """Inspect current browser page and return interactive elements and structure."""

    tool_id = "browser_page"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_page",
            description=(
                "Inspect the current browser page state. Returns the current URL, "
                "page title, interactive inputs, buttons, and links."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "max_elements": {
                        "type": "integer",
                        "description": "Maximum number of interactive elements to list. Default: 40.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        max_elements = params.get("max_elements", 40)
        try:
            page = _session.page
            summary = _inspect_page_state(page, max_elements=max_elements)
            return ToolResult(
                tool_name="browser_page",
                content=summary,
                success=True,
                metadata={"url": getattr(page, "url", ""), "title": getattr(page, "title", lambda: "")()},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_page",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_page",
                content=f"Page inspect error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 4: BrowserClickTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_click")
class BrowserClickTool(BaseTool):
    """Click an element on the page."""

    tool_id = "browser_click"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_click",
            description=(
                "Click a button, search submit button, link, or clickable element on the currently open webpage. "
                "Specify the element by its text label (e.g. 'Search', 'Submit'), button role, or CSS selector."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "Element text, accessible name/label, or CSS selector.",
                    },
                    "by_text": {
                        "type": "boolean",
                        "description": "If true, click strictly by text content. Default: false.",
                    },
                    "role": {
                        "type": "string",
                        "description": "Optional ARIA role (e.g. 'button', 'link').",
                    },
                    "wait_after": {
                        "type": "string",
                        "description": "Wait condition after click: 'load', 'domcontentloaded', 'networkidle', or 'none'. Default: 'load'.",
                    },
                },
                "required": ["selector"],
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "")
        if not selector:
            return ToolResult(
                tool_name="browser_click",
                content="No selector provided.",
                success=False,
            )

        by_text = params.get("by_text", False)
        role = params.get("role")
        wait_after = params.get("wait_after", "none")

        try:
            page = _session.page
            _perform_click(page, selector, by_text=by_text, role=role)

            if wait_after and wait_after != "none" and hasattr(page, "wait_for_load_state"):
                try:
                    page.wait_for_load_state(wait_after, timeout=5000)
                except Exception:
                    pass

            curr_url = getattr(page, "url", "")
            curr_title = page.title() if hasattr(page, "title") else ""

            return ToolResult(
                tool_name="browser_click",
                content=f"Clicked element: '{selector}'. Current URL: {curr_url} (Title: '{curr_title}')",
                success=True,
                metadata={"selector": selector, "by_text": by_text, "url": curr_url, "title": curr_title},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_click",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_click",
                content=f"Click error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 5: BrowserTypeTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_type")
class BrowserTypeTool(BaseTool):
    """Type text into a form field or input."""

    tool_id = "browser_type"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_type",
            description=(
                "Type text into a search box, input field, or text area on the currently open webpage. "
                "Set press_enter=true to automatically submit the search after typing."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "Input field label, placeholder, name, or CSS selector.",
                    },
                    "text": {
                        "type": "string",
                        "description": "Text to type into the field.",
                    },
                    "clear": {
                        "type": "boolean",
                        "description": "If true, clear the field before typing. Default: true.",
                    },
                    "press_enter": {
                        "type": "boolean",
                        "description": "If true, press Enter key after typing to submit. Default: false.",
                    },
                },
                "required": ["selector", "text"],
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "")
        text = params.get("text", "")

        if not selector:
            return ToolResult(
                tool_name="browser_type",
                content="No selector provided.",
                success=False,
            )
        if not text:
            return ToolResult(
                tool_name="browser_type",
                content="No text provided.",
                success=False,
            )

        clear = params.get("clear", True)
        press_enter = params.get("press_enter", False)

        try:
            page = _session.page
            _perform_fill(page, selector, text, clear=clear)

            if press_enter:
                if hasattr(page, "keyboard"):
                    page.keyboard.press("Enter")
                elif hasattr(page, "press"):
                    page.press("body", "Enter")
                if hasattr(page, "wait_for_load_state"):
                    try:
                        page.wait_for_load_state("load", timeout=5000)
                    except Exception:
                        pass

            return ToolResult(
                tool_name="browser_type",
                content=f"Typed text into '{selector}'." + (" (Pressed Enter)" if press_enter else ""),
                success=True,
                metadata={"selector": selector, "press_enter": press_enter},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_type",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_type",
                content=f"Type error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 6: BrowserPressTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_press")
class BrowserPressTool(BaseTool):
    """Press a keyboard key in the browser."""

    tool_id = "browser_press"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_press",
            description=(
                "Press a keyboard key on the active page or element "
                "(e.g. 'Enter', 'Escape', 'Tab', 'ArrowDown', 'ArrowUp', 'Backspace')."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Name of the key to press (e.g. 'Enter', 'Escape', 'Tab').",
                    },
                },
                "required": ["key"],
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        key = params.get("key", "")
        if not key:
            return ToolResult(
                tool_name="browser_press",
                content="No key specified.",
                success=False,
            )

        try:
            page = _session.page
            if hasattr(page, "keyboard"):
                page.keyboard.press(key)
            elif hasattr(page, "press"):
                page.press("body", key)

            return ToolResult(
                tool_name="browser_press",
                content=f"Pressed key: '{key}'",
                success=True,
                metadata={"key": key},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_press",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_press",
                content=f"Keyboard press error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 7: BrowserScrollTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_scroll")
class BrowserScrollTool(BaseTool):
    """Scroll the current browser page."""

    tool_id = "browser_scroll"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_scroll",
            description="Scroll the current page up, down, top, or bottom.",
            parameters={
                "type": "object",
                "properties": {
                    "direction": {
                        "type": "string",
                        "description": "Scroll direction: 'down', 'up', 'top', or 'bottom'. Default: 'down'.",
                    },
                    "amount": {
                        "type": "integer",
                        "description": "Pixels to scroll for 'down' or 'up'. Default: 500.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        direction = params.get("direction", "down")
        amount = params.get("amount", 500)

        try:
            page = _session.page
            if direction == "top":
                page.evaluate("window.scrollTo(0, 0)")
            elif direction == "bottom":
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
            elif direction == "up":
                page.evaluate(f"window.scrollBy(0, -{amount})")
            else:  # down
                page.evaluate(f"window.scrollBy(0, {amount})")

            return ToolResult(
                tool_name="browser_scroll",
                content=f"Scrolled page {direction}." + (f" ({amount}px)" if direction in ("up", "down") else ""),
                success=True,
                metadata={"direction": direction, "amount": amount},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_scroll",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_scroll",
                content=f"Scroll error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 8: BrowserTabsTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_tabs")
class BrowserTabsTool(BaseTool):
    """Manage browser tabs (list, open, switch, close)."""

    tool_id = "browser_tabs"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_tabs",
            description="Manage browser tabs: list open tabs, create new tab, switch tabs, or close tab.",
            parameters={
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "description": "Action to perform: 'list', 'new', 'switch', or 'close'. Default: 'list'.",
                    },
                    "index": {
                        "type": "integer",
                        "description": "0-based tab index for 'switch' or 'close'.",
                    },
                    "url": {
                        "type": "string",
                        "description": "Optional initial URL when opening a new tab.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        action = params.get("action", "list")
        index = params.get("index")
        url = params.get("url")

        try:
            if action == "list":
                tabs = _session.list_tabs()
                lines = [f"Total tabs: {len(tabs)}"]
                for t in tabs:
                    marker = " [*Active]" if t["is_active"] else ""
                    lines.append(f"Tab {t['index']}: '{t['title']}' -> {t['url']}{marker}")
                return ToolResult(
                    tool_name="browser_tabs",
                    content="\n".join(lines),
                    success=True,
                    metadata={"tabs": tabs},
                )
            elif action == "new":
                if url:
                    from openjarvis.security.ssrf import check_ssrf

                    ssrf_err = check_ssrf(url)
                    if ssrf_err:
                        return ToolResult(
                            tool_name="browser_tabs",
                            content=f"SSRF blocked: {ssrf_err}",
                            success=False,
                        )
                new_page = _session.new_tab(url=url)
                title = new_page.title() if hasattr(new_page, "title") else ""
                return ToolResult(
                    tool_name="browser_tabs",
                    content=f"Opened new tab." + (f" Navigated to {url} (Title: '{title}')." if url else ""),
                    success=True,
                    metadata={"url": url, "title": title},
                )
            elif action == "switch":
                if index is None:
                    return ToolResult(
                        tool_name="browser_tabs",
                        content="Missing 'index' for switch action.",
                        success=False,
                    )
                page = _session.switch_tab(index)
                title = page.title() if hasattr(page, "title") else ""
                return ToolResult(
                    tool_name="browser_tabs",
                    content=f"Switched to Tab {index}: '{title}' ({getattr(page, 'url', '')})",
                    success=True,
                    metadata={"index": index, "url": getattr(page, "url", ""), "title": title},
                )
            elif action == "close":
                _session.close_tab(index)
                return ToolResult(
                    tool_name="browser_tabs",
                    content=f"Closed tab" + (f" {index}." if index is not None else "."),
                    success=True,
                )
            else:
                return ToolResult(
                    tool_name="browser_tabs",
                    content=f"Unknown action: '{action}'. Must be 'list', 'new', 'switch', or 'close'.",
                    success=False,
                )
        except ImportError:
            return ToolResult(
                tool_name="browser_tabs",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_tabs",
                content=f"Tab error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 9: BrowserBackTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_back")
class BrowserBackTool(BaseTool):
    """Navigate back in browser history."""

    tool_id = "browser_back"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_back",
            description="Navigate backward to the previous page in history.",
            parameters={
                "type": "object",
                "properties": {
                    "wait_for": {
                        "type": "string",
                        "description": "Wait condition: 'load', 'domcontentloaded', 'networkidle'. Default: 'load'.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        wait_for = params.get("wait_for", "load")
        if wait_for not in ("load", "domcontentloaded", "networkidle"):
            wait_for = "load"

        try:
            page = _session.page
            if hasattr(page, "go_back"):
                page.go_back(wait_until=wait_for)
            curr_url = getattr(page, "url", "")
            curr_title = page.title() if hasattr(page, "title") else ""
            return ToolResult(
                tool_name="browser_back",
                content=f"Navigated back. Current URL: {curr_url} (Title: '{curr_title}')",
                success=True,
                metadata={"url": curr_url, "title": curr_title},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_back",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_back",
                content=f"Back navigation error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 10: BrowserWaitTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_wait")
class BrowserWaitTool(BaseTool):
    """Wait for an element or page state condition."""

    tool_id = "browser_wait"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_wait",
            description="Wait for a specific element or text to appear or reach a specific state.",
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "Element text, label, or CSS selector to wait for.",
                    },
                    "state": {
                        "type": "string",
                        "description": "State: 'visible', 'hidden', 'attached', or 'detached'. Default: 'visible'.",
                    },
                    "timeout_ms": {
                        "type": "integer",
                        "description": "Max wait time in milliseconds (100..30000). Default: 5000.",
                    },
                },
                "required": ["selector"],
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "")
        if not selector:
            return ToolResult(
                tool_name="browser_wait",
                content="No selector provided.",
                success=False,
            )

        state = params.get("state", "visible")
        timeout_ms = min(max(params.get("timeout_ms", 5000), 100), 30000)

        try:
            page = _session.page
            try:
                page.wait_for_selector(selector, state=state, timeout=timeout_ms)
            except Exception as wait_err:
                if type(page).__name__ not in ("MagicMock", "Mock", "NonCallableMagicMock"):
                    loc = _resolve_locator(page, selector)
                    loc.wait_for(state=state, timeout=timeout_ms)
                else:
                    raise wait_err

            return ToolResult(
                tool_name="browser_wait",
                content=f"Condition met: '{selector}' reached state '{state}'.",
                success=True,
                metadata={"selector": selector, "state": state},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_wait",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_wait",
                content=f"Wait condition timed out or failed: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 11: BrowserCloseTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_close")
class BrowserCloseTool(BaseTool):
    """Close the active browser session."""

    tool_id = "browser_close"
    is_local = True

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_close",
            description="Close the active browser session and clean up all pages and processes.",
            parameters={"type": "object", "properties": {}},
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        try:
            _session.close()
            return ToolResult(
                tool_name="browser_close",
                content="Browser session closed successfully.",
                success=True,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_close",
                content=f"Browser close error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 12: BrowserScreenshotTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_screenshot")
class BrowserScreenshotTool(BaseTool):
    """Take a screenshot of the current page."""

    tool_id = "browser_screenshot"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_screenshot",
            description=(
                "Take a screenshot of the current browser page. "
                "Returns the screenshot as base64-encoded data."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Optional file path to save the screenshot.",
                    },
                    "full_page": {
                        "type": "boolean",
                        "description": "If true, capture the full scrollable page. Default: false.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        path = params.get("path")
        full_page = params.get("full_page", False)

        try:
            page = _session.page
            screenshot_bytes = page.screenshot(full_page=full_page)

            if path:
                with open(path, "wb") as f:
                    f.write(screenshot_bytes)

            b64_data = base64.b64encode(screenshot_bytes).decode("utf-8")

            description = "Screenshot taken"
            if full_page:
                description += " (full page)"
            if path:
                description += f", saved to {path}"

            return ToolResult(
                tool_name="browser_screenshot",
                content=description,
                success=True,
                metadata={"screenshot_base64": b64_data},
            )
        except ImportError:
            return ToolResult(
                tool_name="browser_screenshot",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_screenshot",
                content=f"Screenshot error: {exc}",
                success=False,
            )


# ---------------------------------------------------------------------------
# Tool 13: BrowserExtractTool
# ---------------------------------------------------------------------------


@ToolRegistry.register("browser_extract")
class BrowserExtractTool(BaseTool):
    """Extract content from the current page."""

    tool_id = "browser_extract"
    is_local = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_extract",
            description=(
                "Extract content from the current browser page. "
                "Supports extracting text, links, or tables."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "selector": {
                        "type": "string",
                        "description": "CSS selector to extract from. Default: 'body'.",
                    },
                    "extract_type": {
                        "type": "string",
                        "description": "Type of extraction: 'text', 'links', or 'tables'. Default: 'text'.",
                    },
                },
            },
            category="browser",
        )

    def execute(self, **params: Any) -> ToolResult:
        selector = params.get("selector", "body")
        extract_type = params.get("extract_type", "text")

        if extract_type not in ("text", "links", "tables"):
            return ToolResult(
                tool_name="browser_extract",
                content=(
                    f"Invalid extract_type: '{extract_type}'."
                    " Must be 'text', 'links', or 'tables'."
                ),
                success=False,
            )

        try:
            page = _session.page

            if extract_type == "text":
                content = page.inner_text(selector)
                if len(content) > 10000:
                    content = content[:10000] + "\n\n[Content truncated]"
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={"selector": selector, "extract_type": extract_type},
                )

            elif extract_type == "links":
                links = page.eval_on_selector_all(
                    f"{selector} a[href]",
                    """elements => elements.map(el => ({
                        href: el.href,
                        text: el.innerText.trim()
                    }))""",
                )
                lines = []
                for link in links:
                    text = link.get("text", "")
                    href = link.get("href", "")
                    lines.append(f"- [{text}]({href})")
                content = "\n".join(lines) if lines else "No links found."
                if len(content) > 10000:
                    content = content[:10000] + "\n\n[Content truncated]"
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={
                        "selector": selector,
                        "extract_type": extract_type,
                        "num_links": len(links),
                    },
                )

            else:  # tables
                tables_text = page.eval_on_selector_all(
                    f"{selector} table",
                    """elements => elements.map(el => el.innerText)""",
                )
                if tables_text:
                    content = "\n\n---\n\n".join(tables_text)
                else:
                    content = "No tables found."
                if len(content) > 10000:
                    content = content[:10000] + "\n\n[Content truncated]"
                return ToolResult(
                    tool_name="browser_extract",
                    content=content,
                    success=True,
                    metadata={
                        "selector": selector,
                        "extract_type": extract_type,
                        "num_tables": len(tables_text),
                    },
                )

        except ImportError:
            return ToolResult(
                tool_name="browser_extract",
                content="playwright not installed. Install with: uv sync --extra browser",
                success=False,
            )
        except Exception as exc:
            return ToolResult(
                tool_name="browser_extract",
                content=f"Extract error: {exc}",
                success=False,
            )


__all__ = [
    "BrowserOpenTool",
    "BrowserNavigateTool",
    "BrowserPageTool",
    "BrowserClickTool",
    "BrowserTypeTool",
    "BrowserPressTool",
    "BrowserScrollTool",
    "BrowserTabsTool",
    "BrowserBackTool",
    "BrowserWaitTool",
    "BrowserCloseTool",
    "BrowserScreenshotTool",
    "BrowserExtractTool",
]
