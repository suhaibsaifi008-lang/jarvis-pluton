"""Desktop application launcher, URL opener, and generic desktop activation system."""

from __future__ import annotations

import csv
import ctypes
import io
import json
import logging
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
from ctypes import wintypes
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

# Safe application allowlist on Windows: canonical key -> (display_name, exe_name)
_SAFE_WINDOWS_APPS: Dict[str, Tuple[str, str]] = {
    "paint": ("Paint", "mspaint.exe"),
    "mspaint": ("Paint", "mspaint.exe"),
    "microsoft paint": ("Paint", "mspaint.exe"),
    "ms paint": ("Paint", "mspaint.exe"),
    "explorer": ("File Explorer", "explorer.exe"),
    "file explorer": ("File Explorer", "explorer.exe"),
    "windows explorer": ("File Explorer", "explorer.exe"),
    "files": ("File Explorer", "explorer.exe"),
    "calc": ("Calculator", "calc.exe"),
    "calculator": ("Calculator", "calc.exe"),
    "microsoft calculator": ("Calculator", "calc.exe"),
    "notepad": ("Notepad", "notepad.exe"),
    "microsoft notepad": ("Notepad", "notepad.exe"),
    "text editor": ("Notepad", "notepad.exe"),
    "taskmgr": ("Task Manager", "taskmgr.exe"),
    "task manager": ("Task Manager", "taskmgr.exe"),
    "cmd": ("Command Prompt", "cmd.exe"),
    "command prompt": ("Command Prompt", "cmd.exe"),
    "powershell": ("PowerShell", "powershell.exe"),
}

_APP_TITLE_KEYWORDS: Dict[str, List[str]] = {
    "paint": ["paint", "untitled - paint"],
    "explorer": ["file explorer", "explorer", "this pc", "home", "downloads", "documents", "desktop"],
    "calc": ["calculator", "calc"],
    "notepad": ["notepad", "untitled - notepad"],
    "taskmgr": ["task manager", "taskmgr"],
    "cmd": ["cmd.exe", "command prompt", r"c:\windows\system32\cmd.exe"],
    "powershell": ["powershell", "windows powershell"],
}

# Known browser candidate paths
_BRAVE_CANDIDATE_PATHS = [
    r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
    r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe",
]

_CHROME_CANDIDATE_PATHS = [
    r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]

_EDGE_CANDIDATE_PATHS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe",
]


# Win32 desktop introspection
if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, _WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumDesktopWindows.restype = wintypes.BOOL

    _user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _user32.OpenInputDesktop.restype = wintypes.HANDLE

    _user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    _user32.CloseDesktop.restype = wintypes.BOOL

    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL

    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int

    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int


def list_interactive_windows() -> List[Dict[str, Any]]:
    """Enumerate visible top-level windows on the user's interactive desktop via Win32 API."""
    if sys.platform != "win32":
        return []

    hdesk = _user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_ENUMERATE
    if not hdesk:
        return []

    results: List[Dict[str, Any]] = []

    def callback(hwnd: Any, lparam: Any) -> bool:
        if _user32.IsWindowVisible(hwnd):
            length = _user32.GetWindowTextLengthW(hwnd)
            cbuf = ctypes.create_unicode_buffer(256)
            _user32.GetClassNameW(hwnd, cbuf, 256)
            cls_name = cbuf.value.strip()

            pid = wintypes.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))

            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                _user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
            else:
                title = ""

            # Recognize Explorer folder windows even if title is blank or held in child XAML island
            if not title and cls_name in ("CabinetWClass", "ExploreWClass"):
                title = "File Explorer"

            if title:
                results.append({"pid": pid.value, "title": title, "class": cls_name, "hwnd": hwnd})
        return True

    cb = _WNDENUMPROC(callback)
    _user32.EnumDesktopWindows(hdesk, cb, 0)
    _user32.CloseDesktop(hdesk)
    return results


def verify_interactive_window(
    target_name: str,
    exe_name: str = "",
    title_keywords: Optional[List[str]] = None,
    expected_pid: Optional[int] = None,
    timeout_seconds: float = 2.5,
    poll_interval: float = 0.05,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Verify that a top-level visible window appears on the user's interactive desktop.

    Returns (success, window_info_dict).
    """
    if sys.platform != "win32":
        return True, {"platform": sys.platform}

    keywords = [k.lower() for k in (title_keywords or [])]
    target_lower = target_name.lower()
    user_prof = os.environ.get("USERPROFILE", "")
    user_base = os.path.basename(user_prof).lower() if user_prof else ""

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            windows = list_interactive_windows()
            for w in windows:
                pid = w["pid"]
                title = w["title"]
                title_lower = title.lower()

                if expected_pid and pid == expected_pid:
                    return True, {"pid": pid, "window_title": title, "image": exe_name}

                if any(kw in title_lower for kw in keywords):
                    return True, {"pid": pid, "window_title": title, "image": exe_name}

                if "calc" in target_lower and "calculator" in title_lower:
                    return True, {"pid": pid, "window_title": title, "image": exe_name}

                if "paint" in target_lower and "paint" in title_lower:
                    return True, {"pid": pid, "window_title": title, "image": exe_name}

                if "explorer" in target_lower and (
                    "file explorer" in title_lower
                    or "this pc" in title_lower
                    or "home" in title_lower
                    or "downloads" in title_lower
                    or "documents" in title_lower
                    or (user_base and user_base in title_lower)
                    or (w.get("class") in ("CabinetWClass", "ExploreWClass", "Progman"))
                ):
                    return True, {"pid": pid, "window_title": "File Explorer", "image": exe_name}
        except Exception:
            pass
        time.sleep(poll_interval)

    return False, None


def find_brave_executable() -> Optional[str]:
    """Locate the installed Brave browser executable on Windows."""
    for raw_path in _BRAVE_CANDIDATE_PATHS:
        expanded = os.path.expandvars(raw_path)
        if os.path.isfile(expanded):
            return expanded
    which_path = shutil.which("brave") or shutil.which("brave.exe")
    if which_path and os.path.isfile(which_path):
        return which_path
    return None


def find_chrome_executable() -> Optional[str]:
    """Locate the installed Google Chrome browser executable on Windows."""
    for raw_path in _CHROME_CANDIDATE_PATHS:
        expanded = os.path.expandvars(raw_path)
        if os.path.isfile(expanded):
            return expanded
    which_path = shutil.which("chrome") or shutil.which("chrome.exe")
    if which_path and os.path.isfile(which_path):
        return which_path
    return None


def find_edge_executable() -> Optional[str]:
    """Locate the installed Microsoft Edge browser executable on Windows."""
    for raw_path in _EDGE_CANDIDATE_PATHS:
        expanded = os.path.expandvars(raw_path)
        if os.path.isfile(expanded):
            return expanded
    which_path = shutil.which("msedge") or shutil.which("msedge.exe")
    if which_path and os.path.isfile(which_path):
        return which_path
    return None


def sanitize_url(raw_url: str) -> Optional[str]:
    """Validate and normalize a user-provided URL."""
    url = (raw_url or "").strip()
    if not url:
        return None

    # Handle domain shortcuts
    shortcuts = {
        "youtube": "https://www.youtube.com/",
        "youtube.com": "https://www.youtube.com/",
        "www.youtube.com": "https://www.youtube.com/",
        "google": "https://www.google.com/",
        "google.com": "https://www.google.com/",
        "www.google.com": "https://www.google.com/",
        "github": "https://www.github.com/",
        "github.com": "https://www.github.com/",
        "www.github.com": "https://www.github.com/",
        "reddit": "https://www.reddit.com/",
        "reddit.com": "https://www.reddit.com/",
        "www.reddit.com": "https://www.reddit.com/",
        "wikipedia": "https://www.wikipedia.org/",
        "wikipedia.org": "https://www.wikipedia.org/",
        "www.wikipedia.org": "https://www.wikipedia.org/",
    }
    shortcut = shortcuts.get(url.lower())
    if shortcut:
        return shortcut

    if not url.startswith("http://") and not url.startswith("https://"):
        if "." in url and not url.startswith("/"):
            url = "https://" + url
        else:
            return None

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None

    return url


class DesktopActivationManager:
    """Dynamic discovery and activation manager for arbitrary installed applications, shell resources, files, folders, and URIs."""

    @staticmethod
    def is_packaged_appx_alias(exe_path: str) -> bool:
        """Check if an executable path is a Windows Modern AppX execution alias."""
        if not exe_path or sys.platform != "win32":
            return False
        norm = os.path.normpath(exe_path).lower()
        return "microsoft\\windowsapps" in norm or "windowsapps" in norm

    @classmethod
    def activate_target(
        cls,
        target_name: str,
        exe_name: str,
        title_keywords: Optional[List[str]] = None,
        timeout_seconds: float = 3.0,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Dynamically select and execute the appropriate activation strategy for any target."""
        raw = target_name.strip()
        keywords = list(title_keywords or [])

        # 1. Strategy: Shell Resource (e.g. shell:AppsFolder\..., shell:Personal)
        if raw.lower().startswith("shell:"):
            try:
                subprocess.Popen(["explorer.exe", raw], shell=False, creationflags=0)
                verified, win_info = verify_interactive_window(
                    target_name=raw,
                    title_keywords=keywords or ["paint", "explorer", "this pc", "calculator"],
                    timeout_seconds=timeout_seconds,
                )
                if not verified:
                    return False, {
                        "action": "shell_resource",
                        "target": raw,
                        "error": f"Shell resource '{raw}' was initiated, but no visible window appeared within {timeout_seconds} seconds.",
                    }
                return True, {
                    "action": "shell_resource",
                    "target": raw,
                    "pid": win_info.get("pid") if win_info else None,
                    "window_title": win_info.get("window_title") if win_info else None,
                }
            except Exception as exc:
                return False, {"target": raw, "error": f"Failed to activate shell resource '{raw}': {exc}"}

        # 2. Strategy: File Explorer Shell Target
        if exe_name.lower() == "explorer.exe" or "explorer" in raw.lower():
            target_folder = os.environ.get("USERPROFILE", r"C:\Windows")
            try:
                subprocess.Popen(["explorer.exe", target_folder], shell=False, creationflags=0)
                verified, win_info = verify_interactive_window(
                    target_name="File Explorer",
                    exe_name="explorer.exe",
                    title_keywords=keywords or ["file explorer", "explorer", "this pc", "home", "downloads", "documents", os.path.basename(target_folder).lower()],
                    timeout_seconds=timeout_seconds,
                )
                if not verified:
                    return False, {
                        "action": "launch_application",
                        "target": "File Explorer",
                        "error": f"File Explorer process was initiated, but no visible window appeared on the interactive desktop within {timeout_seconds} seconds.",
                    }
                return True, {
                    "action": "launch_application",
                    "target": "File Explorer",
                    "executable": r"C:\Windows\explorer.exe",
                    "pid": win_info.get("pid") if win_info else None,
                    "window_title": win_info.get("window_title") if win_info else None,
                }
            except Exception as exc:
                return False, {"target": "File Explorer", "error": f"Failed to launch File Explorer: {exc}"}

        # 3. Strategy: Executable Discovery (System32, PATH, App Paths)
        exe_path = shutil.which(exe_name)
        if not exe_path and sys.platform == "win32":
            system_root = os.environ.get("SystemRoot", r"C:\Windows")
            for cand_dir in [os.path.join(system_root, "System32"), system_root]:
                cand = os.path.join(cand_dir, exe_name)
                if os.path.isfile(cand):
                    exe_path = cand
                    break

        if not exe_path:
            return False, {
                "action": "launch_application",
                "target": raw,
                "error": f"Executable '{exe_name}' for '{raw}' could not be located on the system.",
            }

        # 4. Strategy: Packaged Modern AppX Execution Alias (Windows 11 Paint, etc.)
        if cls.is_packaged_appx_alias(exe_path):
            stem = Path(exe_path).stem.lower()
            try:
                appx_targets = {
                    "mspaint": r"shell:AppsFolder\Microsoft.Paint_8wekyb3d8bbwe!App",
                    "calc": r"shell:AppsFolder\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App",
                }
                shell_target = appx_targets.get(stem, f"shell:AppsFolder\\{stem}")
                subprocess.Popen(["explorer.exe", shell_target], shell=False, creationflags=0)

                verified, win_info = verify_interactive_window(
                    target_name=raw,
                    exe_name=exe_name,
                    title_keywords=keywords or [raw.lower(), stem],
                    timeout_seconds=timeout_seconds,
                )
                if not verified:
                    return False, {
                        "action": "launch_application",
                        "target": raw,
                        "executable": exe_path,
                        "error": f"{raw} process was initiated, but no visible window appeared on the interactive desktop within {timeout_seconds} seconds.",
                    }
                return True, {
                    "action": "launch_application",
                    "target": raw,
                    "executable": exe_path,
                    "pid": win_info.get("pid") if win_info else None,
                    "window_title": win_info.get("window_title") if win_info else None,
                }
            except Exception as exc:
                return False, {"target": raw, "error": f"Failed to activate AppX application '{raw}': {exc}"}

        # 5. Strategy: Win32 Subprocess Execution
        try:
            proc = subprocess.Popen(
                [exe_path],
                shell=False,
                close_fds=(sys.platform != "win32"),
                creationflags=0,
            )
            pid = proc.pid if hasattr(proc, "pid") else None

            verified, win_info = verify_interactive_window(
                target_name=raw,
                exe_name=exe_name,
                title_keywords=keywords or [raw.lower(), Path(exe_path).stem.lower()],
                expected_pid=pid,
                timeout_seconds=timeout_seconds,
            )

            if not verified:
                return False, {
                    "action": "launch_application",
                    "target": raw,
                    "executable": exe_path,
                    "error": f"{raw} process was initiated, but no visible window appeared on the interactive desktop within {timeout_seconds} seconds.",
                }

            return True, {
                "action": "launch_application",
                "target": raw,
                "executable": exe_path,
                "pid": win_info.get("pid", pid) if win_info else pid,
                "window_title": win_info.get("window_title") if win_info else None,
            }
        except Exception as exc:
            return False, {"target": raw, "error": f"Failed to launch '{raw}': {exc}"}


@ToolRegistry.register("launch_application")
class LaunchApplicationTool(BaseTool):
    """Launch a safe local Windows desktop application."""

    tool_id = "launch_application"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="launch_application",
            description=(
                "Launch a safe local desktop application on the host machine "
                "(e.g. Paint, File Explorer, Calculator, Notepad)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "application": {
                        "type": "string",
                        "description": (
                            "Name of the application to launch (e.g. 'paint', 'file explorer', "
                            "'calculator', 'notepad')."
                        ),
                    },
                },
                "required": ["application"],
            },
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        raw_app = str(params.get("application", "")).strip().lower()
        if not raw_app:
            return ToolResult(
                tool_name="launch_application",
                content=json.dumps({
                    "success": False,
                    "error": "Application name must not be empty.",
                }),
                success=False,
            )

        match = _SAFE_WINDOWS_APPS.get(raw_app)
        if not match:
            return ToolResult(
                tool_name="launch_application",
                content=json.dumps({
                    "success": False,
                    "error": f"Application '{raw_app}' is not in the safe allowlist. Supported applications include: Paint, File Explorer, Calculator, Notepad.",
                }),
                success=False,
            )

        display_name, exe_name = match
        keywords = _APP_TITLE_KEYWORDS.get(raw_app, [raw_app, display_name])

        success, result_data = DesktopActivationManager.activate_target(
            target_name=display_name,
            exe_name=exe_name,
            title_keywords=keywords,
            timeout_seconds=3.0,
        )

        result_data["success"] = success
        return ToolResult(
            tool_name="launch_application",
            content=json.dumps(result_data),
            success=success,
            metadata=result_data,
        )


@ToolRegistry.register("open_url")
class OpenUrlTool(BaseTool):
    """Open a web URL in the user's desktop browser (e.g. Brave, Chrome, Edge, or default browser)."""

    tool_id = "open_url"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_url",
            description=(
                "Open a validated web URL in the user's desktop browser on Windows "
                "(e.g. Brave, Chrome, Edge, or system default browser)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The URL to navigate to (e.g. 'https://www.youtube.com/').",
                    },
                    "browser": {
                        "type": "string",
                        "description": "Specific browser to use ('brave', 'chrome', 'edge', or 'default').",
                    },
                },
                "required": ["url"],
            },
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        raw_url = str(params.get("url", "")).strip()
        browser_choice = str(params.get("browser", "")).strip().lower()

        valid_url = sanitize_url(raw_url)
        if not valid_url:
            return ToolResult(
                tool_name="open_url",
                content=json.dumps({
                    "success": False,
                    "error": f"Invalid URL '{raw_url}'. Only valid http/https URLs are permitted.",
                }),
                success=False,
            )

        # 1. Brave Browser
        if browser_choice in ("brave", "brave browser"):
            brave_path = find_brave_executable()
            if not brave_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Brave",
                        "url": valid_url,
                        "error": "Brave browser is not installed or executable was not found on this system.",
                    }),
                    success=False,
                )

            try:
                proc = subprocess.Popen(
                    [brave_path, valid_url],
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=0,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)

                verified, win_info = verify_interactive_window(
                    target_name="Brave",
                    exe_name="brave.exe",
                    title_keywords=["brave", "youtube", "google", "github", "reddit", "wikipedia", "new tab"],
                    timeout_seconds=3.0,
                )

                if not verified:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Brave",
                            "url": valid_url,
                            "error": f"Brave was initiated with '{valid_url}', but no visible Brave window appeared on the interactive desktop within 3 seconds.",
                        }),
                        success=False,
                    )

                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": True,
                        "action": "open_url",
                        "browser": "Brave",
                        "url": valid_url,
                        "executable": brave_path,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    }),
                    success=True,
                    metadata={
                        "browser": "Brave",
                        "url": valid_url,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    },
                )
            except Exception as exc:
                logger.exception("Failed to launch Brave with URL %s", valid_url)
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Brave",
                        "url": valid_url,
                        "error": f"Failed to launch Brave browser: {exc}",
                    }),
                    success=False,
                )

        # 2. Google Chrome
        if browser_choice in ("chrome", "google chrome"):
            chrome_path = find_chrome_executable()
            if not chrome_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Chrome",
                        "url": valid_url,
                        "error": "Google Chrome is not installed or executable was not found on this system.",
                    }),
                    success=False,
                )

            try:
                proc = subprocess.Popen(
                    [chrome_path, valid_url],
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=0,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)

                verified, win_info = verify_interactive_window(
                    target_name="Chrome",
                    exe_name="chrome.exe",
                    title_keywords=["chrome", "google chrome", "youtube", "google", "github", "reddit", "wikipedia", "new tab"],
                    timeout_seconds=3.0,
                )

                if not verified:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Chrome",
                            "url": valid_url,
                            "error": f"Chrome was initiated with '{valid_url}', but no visible Chrome window appeared on the interactive desktop within 3 seconds.",
                        }),
                        success=False,
                    )

                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": True,
                        "action": "open_url",
                        "browser": "Chrome",
                        "url": valid_url,
                        "executable": chrome_path,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    }),
                    success=True,
                    metadata={
                        "browser": "Chrome",
                        "url": valid_url,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    },
                )
            except Exception as exc:
                logger.exception("Failed to launch Chrome with URL %s", valid_url)
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Chrome",
                        "url": valid_url,
                        "error": f"Failed to launch Google Chrome: {exc}",
                    }),
                    success=False,
                )

        # 3. Microsoft Edge
        if browser_choice in ("edge", "msedge", "microsoft edge"):
            edge_path = find_edge_executable()
            if not edge_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Edge",
                        "url": valid_url,
                        "error": "Microsoft Edge is not installed or executable was not found on this system.",
                    }),
                    success=False,
                )

            try:
                proc = subprocess.Popen(
                    [edge_path, valid_url],
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=0,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)

                verified, win_info = verify_interactive_window(
                    target_name="Edge",
                    exe_name="msedge.exe",
                    title_keywords=["edge", "microsoft edge", "youtube", "google", "github", "reddit", "wikipedia", "new tab"],
                    timeout_seconds=3.0,
                )

                if not verified:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Edge",
                            "url": valid_url,
                            "error": f"Edge was initiated with '{valid_url}', but no visible Edge window appeared on the interactive desktop within 3 seconds.",
                        }),
                        success=False,
                    )

                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": True,
                        "action": "open_url",
                        "browser": "Edge",
                        "url": valid_url,
                        "executable": edge_path,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    }),
                    success=True,
                    metadata={
                        "browser": "Edge",
                        "url": valid_url,
                        "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                        "delegated_to_existing_instance": delegated,
                        "window_title": win_info.get("window_title") if win_info else None,
                    },
                )
            except Exception as exc:
                logger.exception("Failed to launch Edge with URL %s", valid_url)
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Edge",
                        "url": valid_url,
                        "error": f"Failed to launch Microsoft Edge: {exc}",
                    }),
                    success=False,
                )

        # 4. Default system browser
        try:
            if sys.platform == "win32":
                os.startfile(valid_url)
            else:
                import webbrowser
                webbrowser.open(valid_url)

            verified, win_info = verify_interactive_window(
                target_name="Browser",
                exe_name="",
                title_keywords=["youtube", "google", "github", "reddit", "wikipedia", "brave", "chrome", "edge", "firefox", "browser"],
                timeout_seconds=3.0,
            )

            return ToolResult(
                tool_name="open_url",
                content=json.dumps({
                    "success": True,
                    "action": "open_url",
                    "browser": "default",
                    "url": valid_url,
                    "window_title": win_info.get("window_title") if win_info else None,
                }),
                success=True,
                metadata={
                    "browser": "default",
                    "url": valid_url,
                    "window_title": win_info.get("window_title") if win_info else None,
                },
            )
        except Exception as exc:
            logger.exception("Failed to open URL %s in default browser", valid_url)
            return ToolResult(
                tool_name="open_url",
                content=json.dumps({
                    "success": False,
                    "action": "open_url",
                    "browser": "default",
                    "url": valid_url,
                    "error": f"Failed to open default browser: {exc}",
                }),
                success=False,
            )
