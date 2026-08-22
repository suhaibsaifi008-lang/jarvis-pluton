"""Deterministic command routing for safe, high-confidence OS actions."""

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

    # 1. Application launches
    # Paint
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:microsoft\s+paint|ms\s+paint|paint|mspaint)", text):
        return "launch_application", {"application": "paint"}

    # File Explorer
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:file\s+explorer|windows\s+explorer|explorer|files)", text):
        return "launch_application", {"application": "explorer"}

    # Calculator
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:microsoft\s+calculator|calculator|calc)", text):
        return "launch_application", {"application": "calc"}

    # Notepad
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:microsoft\s+notepad|notepad|text\s+editor)", text):
        return "launch_application", {"application": "notepad"}

    # Task Manager
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:task\s+manager|taskmgr)", text):
        return "launch_application", {"application": "taskmgr"}

    # Command Prompt / PowerShell
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:command\s+prompt|cmd)", text):
        return "launch_application", {"application": "cmd"}
    if re.fullmatch(r"(?:open|launch|start|run)\s+(?:powershell)", text):
        return "launch_application", {"application": "powershell"}

    # 2. Duplicate / redundant target normalization (e.g. "open youtube in youtube", "open google in google")
    duplicate_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)\s+in\s+\1(?:\s+browser|\s+app)?",
        text,
    )
    if duplicate_match:
        target = duplicate_match.group(1)
        return "open_url", {"url": target, "browser": "default"}

    # 3. Specific named browser URL requests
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

    # 4. Open browser standalone
    if re.fullmatch(r"(?:open|launch|start)\s+brave(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.google.com/", "browser": "brave"}
    if re.fullmatch(r"(?:open|launch|start)\s+(?:google\s+)?chrome(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.google.com/", "browser": "chrome"}
    if re.fullmatch(r"(?:open|launch|start)\s+(?:microsoft\s+)?edge(?:\s+browser)?", text):
        return "open_url", {"url": "https://www.bing.com/", "browser": "edge"}

    # 5. Default browser URL requests
    # E.g. "open youtube", "open https://www.youtube.com", "open google in default browser"
    default_url_match = re.fullmatch(
        r"(?:open|launch|start|navigate\s+to|go\s+to)\s+(https?://\S+|youtube|google|github|reddit|wikipedia|[\w.-]+\.[a-z]{2,}(?:/\S*)?)(?:\s+in\s+(?:the\s+)?(?:default\s+browser|browser))?",
        text,
    )
    if default_url_match:
        target = default_url_match.group(1)
        return "open_url", {"url": target, "browser": "default"}

    return None
