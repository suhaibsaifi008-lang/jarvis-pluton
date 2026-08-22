"""Deterministic command routing for safe, high-confidence OS and application actions."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple


_COMMON_WEB_SERVICES = {
    "youtube": "https://www.youtube.com/",
    "google": "https://www.google.com/",
    "github": "https://github.com/",
    "reddit": "https://www.reddit.com/",
    "wikipedia": "https://www.wikipedia.org/",
    "gmail": "https://mail.google.com/",
    "twitter": "https://x.com/",
    "x": "https://x.com/",
    "linkedin": "https://www.linkedin.com/",
    "amazon": "https://www.amazon.com/",
    "netflix": "https://www.netflix.com/",
    "bing": "https://www.bing.com/",
    "duckduckgo": "https://duckduckgo.com/",
    "facebook": "https://www.facebook.com/",
    "instagram": "https://www.instagram.com/",
    "twitch": "https://www.twitch.tv/",
    "spotify web": "https://open.spotify.com/",
    "chatgpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/",
}

_COMMON_DESKTOP_APPS = {
    "calculator",
    "calc",
    "paint",
    "mspaint",
    "notepad",
    "file explorer",
    "explorer",
    "command prompt",
    "cmd",
    "powershell",
    "terminal",
    "task manager",
    "taskmgr",
    "control panel",
    "settings",
    "word",
    "excel",
    "powerpoint",
    "spotify",
    "discord",
    "minecraft",
    "slack",
    "zoom",
    "vlc",
}


def match_deterministic_command(user_text: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Match high-confidence, single-turn computer commands.

    Distinguishes desktop application launching from browser navigation and new-tab operations.
    Returns (tool_name, arguments_dict) if matched, otherwise None.
    """
    raw_text = (user_text or "").strip()
    if not raw_text:
        return None

    # Direct bare URL input (e.g. "https://www.youtube.com/", "http://localhost:3000")
    if re.fullmatch(r"https?://\S+", raw_text):
        return "open_url", {"url": raw_text, "browser": "default"}

    text = raw_text.lower()
    # Remove trailing punctuation (e.g. '.', '!', '?')
    text = re.sub(r"[.!?]+$", "", text).strip()

    # 1. Action prefix check
    action_match = re.match(r"^(?:open|launch|start|navigate\s+to|go\s+to)\s+(.+)$", text, re.IGNORECASE)
    if not action_match:
        return None

    rest = action_match.group(1).strip()

    # Reject compound multi-step commands (e.g. "open calculator and calculate 5 multiplied by 6")
    if re.search(r"\b(and\s+calculate|and\s+search|then|after\s+that|and\s+play)\b", rest):
        return None

    # 2. Extract Tab / Window modifiers
    new_tab = False
    new_window = False

    new_tab_match = re.search(r"\bin\s+(?:a\s+)?new\s+tab\b", rest)
    if new_tab_match:
        new_tab = True
        rest = (rest[:new_tab_match.start()] + " " + rest[new_tab_match.end():]).strip()

    new_window_match = re.search(r"\bin\s+(?:a\s+)?new\s+window\b", rest)
    if new_window_match:
        new_window = True
        rest = (rest[:new_window_match.start()] + " " + rest[new_window_match.end():]).strip()

    current_tab_match = re.search(r"\bin\s+(?:the\s+)?(?:current|same)\s+tab\b", rest)
    if current_tab_match:
        new_tab = False
        rest = (rest[:current_tab_match.start()] + " " + rest[current_tab_match.end():]).strip()

    # 3. Extract Browser modifiers
    browser = "default"

    brave_match = re.search(r"\b(?:in|using|on|with)\s+(?:the\s+)?brave(?:\s+browser)?\b", rest)
    if brave_match:
        browser = "brave"
        rest = (rest[:brave_match.start()] + " " + rest[brave_match.end():]).strip()

    chrome_match = re.search(r"\b(?:in|using|on|with)\s+(?:the\s+)?(?:google\s+)?chrome(?:\s+browser)?\b", rest)
    if chrome_match:
        browser = "chrome"
        rest = (rest[:chrome_match.start()] + " " + rest[chrome_match.end():]).strip()

    edge_match = re.search(r"\b(?:in|using|on|with)\s+(?:the\s+)?(?:microsoft\s+)?edge(?:\s+browser)?\b", rest)
    if edge_match:
        browser = "edge"
        rest = (rest[:edge_match.start()] + " " + rest[edge_match.end():]).strip()

    default_match = re.search(r"\b(?:in|using|on|with)\s+(?:the\s+)?(?:default\s+browser|browser)\b", rest)
    if default_match:
        if browser == "default":
            browser = "default"
        rest = (rest[:default_match.start()] + " " + rest[default_match.end():]).strip()

    # Clean up redundant spaces and trailing words
    rest = re.sub(r"\s+", " ", rest).strip()

    # Redundant target normalization (e.g. "youtube in youtube", "google in google")
    duplicate_match = re.fullmatch(r"(\S+)\s+in\s+\1", rest)
    if duplicate_match:
        rest = duplicate_match.group(1)

    target = rest.strip()
    if not target:
        # User requested just "open brave browser" or "open chrome"
        if browser != "default":
            default_url = "https://www.google.com/" if browser != "edge" else "https://www.bing.com/"
            args: Dict[str, Any] = {"url": default_url, "browser": browser}
            if new_tab:
                args["new_tab"] = True
            if new_window:
                args["new_window"] = True
            return "open_url", args
        return None

    # 4. Standalone Browser Open Requests without modifiers
    if not new_tab and not new_window and browser == "default":
        if re.fullmatch(r"brave(?:\s+browser)?", target):
            return "open_url", {"url": "https://www.google.com/", "browser": "brave"}
        if re.fullmatch(r"(?:google\s+)?chrome(?:\s+browser)?", target):
            return "open_url", {"url": "https://www.google.com/", "browser": "chrome"}
        if re.fullmatch(r"(?:microsoft\s+)?edge(?:\s+browser)?", target):
            return "open_url", {"url": "https://www.bing.com/", "browser": "edge"}

    # 5. Classify Browser Navigation vs Desktop Application
    is_explicit_browser_intent = (new_tab or new_window or browser != "default")

    # Check if target is a known web service or URL pattern
    is_url_scheme = target.startswith(("http://", "https://", "www."))
    is_domain_pattern = bool(re.fullmatch(r"[\w.-]+\.[a-z]{2,}(?:/\S*)?", target))
    is_known_web_service = (target in _COMMON_WEB_SERVICES)

    if is_explicit_browser_intent or is_url_scheme or is_domain_pattern or is_known_web_service:
        # Resolve target URL
        if is_known_web_service:
            resolved_url = _COMMON_WEB_SERVICES[target]
        elif is_url_scheme:
            resolved_url = target
        elif is_domain_pattern:
            resolved_url = f"https://{target}/" if not target.endswith("/") else f"https://{target}"
        else:
            resolved_url = f"https://{target}"

        args = {
            "url": resolved_url,
            "browser": browser,
        }
        if new_tab:
            args["new_tab"] = True
        if new_window:
            args["new_window"] = True

        return "open_url", args

    # 6. Generic Desktop Application Launch
    app_name = target
    # Reject compound multi-step phrases
    if re.search(r"\b(and|then|after\s+that|also|with|to)\b", app_name):
        return None

    if app_name.endswith(".exe"):
        app_name = app_name[:-4]

    return "launch_application", {"application": app_name}
