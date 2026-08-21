"""Deterministic integration tests for OpenJarvis browser automation using a local HTTP server."""

from __future__ import annotations

import http.server
import threading
from typing import Generator
import pytest

from openjarvis.tools.browser import (
    BrowserBackTool,
    BrowserClickTool,
    BrowserCloseTool,
    BrowserNavigateTool,
    BrowserOpenTool,
    BrowserPageTool,
    BrowserPressTool,
    BrowserScrollTool,
    BrowserTabsTool,
    BrowserTypeTool,
    BrowserWaitTool,
    _session,
)

HTML_FIXTURE = """<!DOCTYPE html>
<html>
<head>
    <title>OpenJarvis Test Page</title>
</head>
<body>
    <h1>Welcome to OpenJarvis Testing</h1>
    <p id="description">This is a local fixture for testing browser automation.</p>

    <form id="search-form" onsubmit="event.preventDefault(); document.getElementById('search-result').innerText = 'Searched: ' + document.getElementById('query').value;">
        <label for="query">Search Query:</label>
        <input type="text" id="query" name="q" placeholder="Type search here..." />
        <button type="submit" id="search-btn">Search</button>
    </form>

    <div id="search-result" style="min-height: 20px;">Ready</div>

    <hr/>
    <button id="counter-btn" onclick="let c = document.getElementById('count'); c.innerText = parseInt(c.innerText) + 1;">Click Me</button>
    <span id="count">0</span>

    <hr/>
    <a href="/page2.html" id="link-page2">Go to Page 2</a>
</body>
</html>
"""

HTML_PAGE2 = """<!DOCTYPE html>
<html>
<head>
    <title>OpenJarvis Page 2</title>
</head>
<body>
    <h1>Page 2 Content</h1>
    <a href="/" id="link-home">Back to Home</a>
</body>
</html>
"""


class _LocalTestHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_FIXTURE.encode("utf-8"))
        elif self.path == "/page2.html":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML_PAGE2.encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, format, *args):
        pass  # Quiet logs during test execution


@pytest.fixture(scope="module")
def local_server() -> Generator[str, None, None]:
    from unittest.mock import patch

    server = http.server.HTTPServer(("127.0.0.1", 0), _LocalTestHandler)
    port = server.server_port
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    base_url = f"http://127.0.0.1:{port}"
    with patch("openjarvis.security.ssrf.check_ssrf", return_value=None):
        try:
            yield base_url
        finally:
            server.shutdown()
            server.server_close()


@pytest.fixture(autouse=True)
def cleanup_browser():
    try:
        yield
    finally:
        _session.close()


class TestBrowserIntegration:
    """Integration test suite executing real browser automation workflows."""

    def test_open_navigate_and_page_inspect(self, local_server: str):
        open_tool = BrowserOpenTool()
        res_open = open_tool.execute(headless=True)
        assert res_open.success is True

        nav_tool = BrowserNavigateTool()
        res_nav = nav_tool.execute(url=f"{local_server}/")
        assert res_nav.success is True
        assert "OpenJarvis Test Page" in res_nav.content

        page_tool = BrowserPageTool()
        res_page = page_tool.execute()
        assert res_page.success is True
        assert "Welcome to OpenJarvis Testing" in res_page.content
        assert "[Input]" in res_page.content
        assert "[Button] 'Search'" in res_page.content

    def test_type_and_click_search_form(self, local_server: str):
        nav_tool = BrowserNavigateTool()
        nav_tool.execute(url=f"{local_server}/")

        type_tool = BrowserTypeTool()
        res_type = type_tool.execute(selector="Type search here...", text="Minecraft automation")
        assert res_type.success is True

        click_tool = BrowserClickTool()
        res_click = click_tool.execute(selector="Search")
        assert res_click.success is True

        wait_tool = BrowserWaitTool()
        res_wait = wait_tool.execute(selector="#search-result")
        assert res_wait.success is True

        page_tool = BrowserPageTool()
        res_page = page_tool.execute()
        assert "Searched: Minecraft automation" in res_page.content

    def test_click_counter_button(self, local_server: str):
        nav_tool = BrowserNavigateTool()
        nav_tool.execute(url=f"{local_server}/")

        click_tool = BrowserClickTool()
        res_c1 = click_tool.execute(selector="Click Me")
        assert res_c1.success is True

        res_c2 = click_tool.execute(selector="Click Me")
        assert res_c2.success is True

        page_tool = BrowserPageTool()
        res_page = page_tool.execute()
        assert "2" in res_page.content

    def test_navigation_and_back(self, local_server: str):
        nav_tool = BrowserNavigateTool()
        nav_tool.execute(url=f"{local_server}/")

        click_tool = BrowserClickTool()
        res_click = click_tool.execute(selector="Go to Page 2")
        assert res_click.success is True

        page_tool = BrowserPageTool()
        res_page2 = page_tool.execute()
        assert "Page 2 Content" in res_page2.content

        back_tool = BrowserBackTool()
        res_back = back_tool.execute()
        assert res_back.success is True

        res_home = page_tool.execute()
        assert "Welcome to OpenJarvis Testing" in res_home.content

    def test_multi_tab_workflow(self, local_server: str):
        nav_tool = BrowserNavigateTool()
        nav_tool.execute(url=f"{local_server}/")

        tabs_tool = BrowserTabsTool()
        res_new_tab = tabs_tool.execute(action="new", url=f"{local_server}/page2.html")
        assert res_new_tab.success is True

        res_list = tabs_tool.execute(action="list")
        assert res_list.success is True
        assert "Total tabs: 2" in res_list.content

        res_switch = tabs_tool.execute(action="switch", index=0)
        assert res_switch.success is True

        page_tool = BrowserPageTool()
        res_tab0 = page_tool.execute()
        assert "Welcome to OpenJarvis Testing" in res_tab0.content

        res_close = tabs_tool.execute(action="close", index=1)
        assert res_close.success is True

        res_list_after = tabs_tool.execute(action="list")
        assert "Total tabs: 1" in res_list_after.content

    def test_keyboard_press_and_scroll(self, local_server: str):
        nav_tool = BrowserNavigateTool()
        nav_tool.execute(url=f"{local_server}/")

        press_tool = BrowserPressTool()
        res_press = press_tool.execute(key="Tab")
        assert res_press.success is True

        scroll_tool = BrowserScrollTool()
        res_scroll_down = scroll_tool.execute(direction="down", amount=200)
        assert res_scroll_down.success is True

        res_scroll_top = scroll_tool.execute(direction="top")
        assert res_scroll_top.success is True

    def test_session_lifecycle_robustness(self, local_server: str):
        open_tool = BrowserOpenTool()
        close_tool = BrowserCloseTool()

        # Double open
        res1 = open_tool.execute(headless=True)
        res2 = open_tool.execute(headless=True)
        assert res1.success is True
        assert res2.success is True

        # Double close
        res_c1 = close_tool.execute()
        res_c2 = close_tool.execute()
        assert res_c1.success is True
        assert res_c2.success is True
