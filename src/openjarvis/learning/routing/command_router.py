"""Deterministic command routing for safe, high-confidence OS and application actions."""

from __future__ import annotations

import re
from typing import Any, Dict, Optional, Tuple


def match_deterministic_command(user_text: str) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Match high-confidence, single-turn computer commands.

    Returns (tool_name, arguments_dict) if matched, otherwise None.
    """
    text = (user_text or "").strip().lower()
    if not text:
        return None

    # Remove trailing punctuation (e.g. '.', '!', '?')
    text = re.sub(r"[.!?]+$", "", text).strip()

    # 0. Direct bare URL input (e.g. "https://www.youtube.com/", "http://localhost:3000")
    if re.fullmatch(r"https?://\S+", user_text.strip()):
        return "open_url", {"url": user_text.strip(), "browser": "default"}

    # 1. Duplicate / redundant target normalization (e.g. "open youtube in youtube", "open google in google")
    duplicate_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)\s+in\s+\1(?:\s+browser|\s+app)?",
        text,
    )
    if duplicate_match:
        target = duplicate_match.group(1)
        return "open_url", {"url": target, "browser": "default"}

    # 2. Specific named browser URL requests
    # Brave
    brave_url_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)\s+in\s+brave(?:\s+browser)?",
        text,
    )
    if brave_url_match:
        target = brave_url_match.group(1)
        return "open_url", {"url": target, "browser": "brave"}

    # Google Chrome
    chrome_url_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)\s+in\s+(?:google\s+)?chrome(?:\s+browser)?",
        text,
    )
    if chrome_url_match:
        target = chrome_url_match.group(1)
        return "open_url", {"url": target, "browser": "chrome"}

    # Microsoft Edge
    edge_url_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)\s+in\s+(?:microsoft\s+)?edge(?:\s+browser)?",
        text,
    )
    if edge_url_match:
        target = edge_url_match.group(1)
        return "open_url", {"url": target, "browser": "edge"}

    # 3. Open browser standalone
    if re.fullmatch(r"(?:open|launch|start)\s+brave(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.google.com/", "browser": "brave"}
    if re.fullmatch(r"(?:open|launch|start)\s+(?:google\s+)?chrome(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.google.com/", "browser": "chrome"}
    if re.fullmatch(r"(?:open|launch|start)\s+(?:microsoft\s+)?edge(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.bing.com/", "browser": "edge"}

    # 4. Default browser URL requests
    # E.g. "open youtube", "open https://www.youtube.com", "open google in default browser"
    default_url_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)(?:\s+in\s+(?:the\s+)?(?:default\s+browser|browser))?",
        text,
    )
    if default_url_match:
        target = default_url_match.group(1)
        return "open_url", {"url": target, "browser": "default"}

    # 5. Generic application launches (Paint, File Explorer, Calculator, Notepad, Copilot, Spotify, Discord, Minecraft, etc.)
    app_launch_match = re.fullmatch(
        r"(?:open|launch|start)\s+(?:the\s+)?([a-zA-Z0-9\s._-]+)",
        text,
    )
    if app_launch_match:
        app_name = app_launch_match.group(1).strip()
        # Reject compound multi-step commands (e.g. "open calculator and calculate 5 multiplied by 6")
        if re.search(r"\b(and|then|after\s+that|also|with|to)\b", app_name):
            return None
        # Ensure it's not a URL or search query with spaces like "open https://..."
        if not app_name.startswith(("http://", "https://", "www.")) and "." not in app_name:
            return "launch_application", {"application": app_name}
        if app_name.endswith(".exe"):
            return "launch_application", {"application": app_name[:-4]}

    return None
