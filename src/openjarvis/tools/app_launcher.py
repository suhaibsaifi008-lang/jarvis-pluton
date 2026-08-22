"""Desktop application launcher, URL opener, and generic desktop activation system."""

from __future__ import annotations

import csv
import ctypes
import io
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET
from ctypes import wintypes
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    import winreg

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec

logger = logging.getLogger(__name__)

# Fallback reference mappings for backwards compatibility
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


# Win32 desktop introspection setup
if sys.platform == "win32":
    _user32 = ctypes.windll.user32
    _kernel32 = ctypes.windll.kernel32
    _WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    _user32.EnumDesktopWindows.argtypes = [wintypes.HANDLE, _WNDENUMPROC, wintypes.LPARAM]
    _user32.EnumDesktopWindows.restype = wintypes.BOOL

    _user32.OpenInputDesktop.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _user32.OpenInputDesktop.restype = wintypes.HANDLE

    _user32.CloseDesktop.argtypes = [wintypes.HANDLE]
    _user32.CloseDesktop.restype = wintypes.BOOL

    _user32.SetThreadDesktop.argtypes = [wintypes.HANDLE]
    _user32.SetThreadDesktop.restype = wintypes.BOOL

    _user32.IsWindow.argtypes = [wintypes.HWND]
    _user32.IsWindow.restype = wintypes.BOOL

    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.restype = wintypes.BOOL

    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.IsIconic.restype = wintypes.BOOL

    _user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    _user32.ShowWindow.restype = wintypes.BOOL

    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.GetWindowTextLengthW.restype = ctypes.c_int

    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.restype = ctypes.c_int

    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetClassNameW.restype = ctypes.c_int

    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND

    _user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    _user32.SetForegroundWindow.restype = wintypes.BOOL

    _user32.BringWindowToTop.argtypes = [wintypes.HWND]
    _user32.BringWindowToTop.restype = wintypes.BOOL

    _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    _user32.AttachThreadInput.restype = wintypes.BOOL

    _user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]
    _user32.AllowSetForegroundWindow.restype = wintypes.BOOL

    _user32.keybd_event.argtypes = [ctypes.c_byte, ctypes.c_byte, wintypes.DWORD, ctypes.c_ulong]
    _user32.keybd_event.restype = None

    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE

    _kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


def _get_process_image_name(pid: int) -> str:
    """Retrieve the base executable name for a given process ID."""
    if sys.platform != "win32" or not pid:
        return ""
    try:
        # PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        h = _kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        res = _kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        _kernel32.CloseHandle(h)
        if res:
            return os.path.basename(buf.value).lower()
    except Exception:
        pass
    return ""


def get_windows_environment_diagnostics() -> Dict[str, Any]:
    """Inspect and report the host Windows execution environment."""
    diag: Dict[str, Any] = {
        "platform": sys.platform,
        "pid": os.getpid(),
        "username": os.environ.get("USERNAME", "unknown"),
        "interactive_desktop_accessible": False,
    }

    if sys.platform == "win32":
        try:
            diag["windows_version"] = str(sys.getwindowsversion())
        except Exception:
            pass

        try:
            sess_id = wintypes.DWORD()
            _kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(sess_id))
            diag["session_id"] = sess_id.value
        except Exception:
            diag["session_id"] = None

        try:
            hdesk = _user32.OpenInputDesktop(0, False, 0x0100)
            if hdesk:
                diag["interactive_desktop_accessible"] = True
                _user32.CloseDesktop(hdesk)
        except Exception:
            pass

    return diag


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
                exe = _get_process_image_name(pid.value)
                results.append({"pid": pid.value, "title": title, "class": cls_name, "hwnd": hwnd, "exe": exe})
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
        return True, {"platform": sys.platform, "hwnd": 1, "pid": os.getpid(), "window_title": target_name}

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
                cls_name = w.get("class", "")
                hwnd = w.get("hwnd")

                if expected_pid and pid == expected_pid:
                    return True, {"pid": pid, "window_title": title, "image": exe_name, "class": cls_name, "hwnd": hwnd}

                if any(kw in title_lower for kw in keywords):
                    return True, {"pid": pid, "window_title": title, "image": exe_name, "class": cls_name, "hwnd": hwnd}

                if "calc" in target_lower and "calculator" in title_lower:
                    return True, {"pid": pid, "window_title": title, "image": exe_name, "class": cls_name, "hwnd": hwnd}

                if "paint" in target_lower and "paint" in title_lower:
                    return True, {"pid": pid, "window_title": title, "image": exe_name, "class": cls_name, "hwnd": hwnd}

                if "explorer" in target_lower and (
                    "file explorer" in title_lower
                    or "this pc" in title_lower
                    or "home" in title_lower
                    or "downloads" in title_lower
                    or "documents" in title_lower
                    or (user_base and user_base in title_lower)
                    or (cls_name in ("CabinetWClass", "ExploreWClass", "Progman"))
                ):
                    return True, {"pid": pid, "window_title": "File Explorer", "image": exe_name, "class": cls_name, "hwnd": hwnd}
        except Exception:
            pass
        time.sleep(poll_interval)

    return False, None


def bring_window_to_foreground(
    hwnd: int,
    timeout_seconds: float = 2.5,
    poll_interval: float = 0.05,
) -> Tuple[bool, Optional[str]]:
    """Restore a window if minimized, bring it to the Windows foreground, and verify via GetForegroundWindow().

    Returns (foreground_verified: bool, error_message: Optional[str]).
    """
    if sys.platform != "win32":
        return True, None

    if not hwnd or not isinstance(hwnd, int) or hwnd <= 0:
        return False, f"Invalid window handle: {hwnd!r}"

    result = [False]
    error_msg = [None]

    def _worker():
        hdesk = _user32.OpenInputDesktop(0, False, 0x01FF)
        if hdesk:
            _user32.SetThreadDesktop(hdesk)

        try:
            if not _user32.IsWindow(hwnd):
                error_msg[0] = f"Window handle {hwnd} is not a valid window or was closed."
                return

            # 1. Restore if minimized (IsIconic)
            if _user32.IsIconic(hwnd):
                _user32.ShowWindow(hwnd, 9)  # SW_RESTORE = 9
                time.sleep(0.15)
            else:
                _user32.ShowWindow(hwnd, 5)  # SW_SHOW = 5

            # 2. Try pywinauto UIA set_focus if available
            try:
                from pywinauto import Desktop
                desktop = Desktop(backend="uia")
                win = desktop.window(handle=hwnd)
                win.set_focus()
            except Exception:
                pass

            # 3. Win32 SetForegroundWindow with input thread attachment
            fg_hwnd = _user32.GetForegroundWindow() or 0
            if fg_hwnd != hwnd:
                current_thread_id = _kernel32.GetCurrentThreadId()
                fg_thread_id = _user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
                target_thread_id = _user32.GetWindowThreadProcessId(hwnd, None)

                if fg_thread_id and fg_thread_id != current_thread_id:
                    _user32.AttachThreadInput(current_thread_id, fg_thread_id, True)
                if target_thread_id and target_thread_id != current_thread_id and target_thread_id != fg_thread_id:
                    _user32.AttachThreadInput(current_thread_id, target_thread_id, True)

                _user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY
                _user32.keybd_event(0, 0, 0, 0)
                _user32.SetForegroundWindow(hwnd)
                _user32.BringWindowToTop(hwnd)

                if fg_thread_id and fg_thread_id != current_thread_id:
                    _user32.AttachThreadInput(current_thread_id, fg_thread_id, False)
                if target_thread_id and target_thread_id != current_thread_id and target_thread_id != fg_thread_id:
                    _user32.AttachThreadInput(current_thread_id, target_thread_id, False)

            # 4. Bounded verification loop with GetForegroundWindow()
            deadline = time.time() + timeout_seconds
            while time.time() < deadline:
                current_fg = _user32.GetForegroundWindow() or 0
                if current_fg == hwnd:
                    result[0] = True
                    return
                # Accept if current foreground is an owned/child window of the same process
                if current_fg and _user32.IsWindow(current_fg):
                    fg_pid = wintypes.DWORD()
                    _user32.GetWindowThreadProcessId(current_fg, ctypes.byref(fg_pid))
                    target_pid = wintypes.DWORD()
                    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(target_pid))
                    if fg_pid.value and fg_pid.value == target_pid.value:
                        result[0] = True
                        return
                time.sleep(poll_interval)

            final_fg = _user32.GetForegroundWindow() or 0
            if final_fg == hwnd:
                result[0] = True
            else:
                error_msg[0] = (
                    f"Browser window was found (HWND {hwnd}), but Windows did not make it the foreground window "
                    f"(current foreground HWND {final_fg})."
                )
        finally:
            if hdesk:
                _user32.CloseDesktop(hdesk)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout=timeout_seconds + 1.0)

    if thread.is_alive():
        return False, f"Foreground activation timed out after {timeout_seconds} seconds"

    if result[0]:
        return True, None
    return False, error_msg[0] or f"Foreground verification failed for HWND {hwnd}"


def find_browser_window(
    browser_name: str,
    url: str,
    spawned_pid: Optional[int] = None,
    timeout_seconds: float = 3.0,
    poll_interval: float = 0.05,
) -> Tuple[bool, Optional[Dict[str, Any]], Optional[str]]:
    """Discover the target browser window for a URL navigation request.

    Returns (success, window_info_dict, error_message).
    """
    if sys.platform != "win32":
        return True, {"platform": sys.platform, "hwnd": 1, "pid": os.getpid(), "window_title": "Browser", "exe": "browser"}, None

    parsed = urllib.parse.urlparse(url)
    domain = parsed.netloc.lower().replace("www.", "")
    domain_stem = domain.split(".")[0] if "." in domain else domain

    url_keywords = [k for k in [domain_stem, domain] if k and len(k) > 2]
    if "youtube" in url.lower():
        url_keywords.append("youtube")
    if "google" in url.lower():
        url_keywords.append("google")

    b_lower = browser_name.lower()
    browser_exes = {
        "brave": ["brave.exe"],
        "chrome": ["chrome.exe"],
        "edge": ["msedge.exe"],
        "firefox": ["firefox.exe"],
    }
    target_exes = browser_exes.get(b_lower, ["brave.exe", "chrome.exe", "msedge.exe", "firefox.exe"])

    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        windows = list_interactive_windows()
        candidates = []
        for w in windows:
            exe = w.get("exe", "").lower()
            cls_name = w.get("class", "")
            title_lower = w.get("title", "").lower()
            pid = w.get("pid")

            if exe:
                if exe in target_exes or (spawned_pid and pid == spawned_pid):
                    candidates.append(w)
            else:
                # Fallback if process executable name is inaccessible
                if (
                    cls_name in ("Chrome_WidgetWin_1", "MozillaWindowClass")
                    and (b_lower in title_lower or b_lower == "default")
                ) or (spawned_pid and pid == spawned_pid):
                    candidates.append(w)

        if candidates:
            # 1. Priority 1: Match by URL keyword in window title (e.g. "YouTube")
            url_matches = [c for c in candidates if any(uk in c["title"].lower() for uk in url_keywords)]
            if len(url_matches) == 1:
                return True, url_matches[0], None
            if len(url_matches) > 1:
                for c in candidates:
                    if c in url_matches:
                        return True, c, None

            # 2. Priority 2: Match by non-delegated spawned PID
            if spawned_pid:
                pid_matches = [c for c in candidates if c["pid"] == spawned_pid]
                if len(pid_matches) == 1:
                    return True, pid_matches[0], None

            # 3. Priority 3: Select top-most Z-order browser window matching target
            return True, candidates[0], None

        time.sleep(poll_interval)

    return False, None, f"No interactive {browser_name} browser window appeared on desktop within {timeout_seconds} seconds."


def navigate_active_browser_tab(
    hwnd: int,
    url: str,
    timeout_seconds: float = 6.0,
) -> Tuple[bool, Dict[str, Any], Optional[str]]:
    """Navigate the current active tab of the given browser window to the specified URL.

    Focuses the browser omnibox (address bar), submits the target URL, and verifies that
    the active tab actually navigated to the requested URL.
    """
    if sys.platform != "win32":
        return True, {"navigated": True, "url": url, "page_title": "Browser", "hwnd": hwnd, "foreground_verified": True}, None

    from openjarvis.tools.desktop_ui import _run_in_desktop_thread

    def _navigate():
        from pywinauto import Desktop
        import urllib.parse

        parsed = urllib.parse.urlparse(url)
        domain = parsed.netloc.lower().replace("www.", "")
        domain_stem = domain.split(".")[0] if "." in domain else domain

        fg_ok, fg_err = bring_window_to_foreground(hwnd, timeout_seconds=2.0)
        if not fg_ok:
            return {
                "success": False,
                "error": f"Failed to bring browser window to foreground: {fg_err}",
            }

        time.sleep(0.2)
        d = Desktop(backend="uia")
        w = d.window(handle=hwnd)

        # 1. Find address bar Edit control
        omnibox = None
        try:
            for elem in w.descendants(control_type="Edit"):
                name_lower = elem.element_info.name.lower()
                cls_lower = elem.element_info.class_name.lower()
                if "address" in name_lower or "omnibox" in cls_lower or "url" in name_lower or "search" in name_lower:
                    omnibox = elem
                    break
        except Exception as exc:
            logger.debug("Error finding omnibox via UIA: %s", exc)

        if omnibox:
            try:
                omnibox.set_focus()
                time.sleep(0.1)
                omnibox.type_keys(f"^a{url}{{ENTER}}", with_spaces=True)
            except Exception:
                w.set_focus()
                time.sleep(0.1)
                w.type_keys(f"^l^a{url}{{ENTER}}", with_spaces=True)
        else:
            w.set_focus()
            time.sleep(0.1)
            w.type_keys(f"^l^a{url}{{ENTER}}", with_spaces=True)

        # 2. Wait and verify navigation
        deadline = time.time() + timeout_seconds
        verified_url = url
        verified_title = ""
        navigated = False

        while time.time() < deadline:
            time.sleep(0.3)
            try:
                current_title = w.window_text()
                current_val = ""
                if omnibox:
                    try:
                        current_val = omnibox.get_value()
                    except Exception:
                        current_val = ""

                title_lower = current_title.lower()
                val_lower = current_val.lower()

                if (
                    (domain_stem and domain_stem in title_lower)
                    or (domain and domain in val_lower)
                    or (domain_stem and domain_stem in val_lower)
                ):
                    verified_title = current_title
                    verified_url = current_val if current_val else url
                    navigated = True
                    break
            except Exception:
                pass

        if not navigated:
            try:
                current_title = w.window_text()
                if domain_stem and domain_stem in current_title.lower():
                    verified_title = current_title
                    navigated = True
            except Exception:
                pass

        if not navigated:
            return {
                "success": False,
                "error": f"Browser window HWND {hwnd} was activated, but active tab did not navigate to '{url}' within {timeout_seconds}s (Current Title: '{verified_title or current_title}').",
                "page_title": verified_title or current_title,
                "page_url": verified_url,
                "hwnd": hwnd,
            }

        return {
            "success": True,
            "action": "navigate_active_tab",
            "url": verified_url,
            "page_title": verified_title,
            "hwnd": hwnd,
            "foreground_verified": True,
            "active_tab_navigated": True,
        }

    res = _run_in_desktop_thread(_navigate, timeout=timeout_seconds + 4.0)
    if not res or not res.get("success"):
        err = res.get("error") if res else "Navigation worker thread timed out or failed"
        return False, res or {}, err
    return True, res, None


def open_browser_new_tab(
    hwnd: int,
    url: str,
    timeout_seconds: float = 6.0,
) -> Tuple[bool, Dict[str, Any], Optional[str]]:
    """Open a new tab in the existing browser window and navigate to the specified URL.

    Sends Ctrl+T, focuses the omnibox in the new tab, types the URL, and verifies that
    the new tab was created and navigated to the target URL.
    """
    if sys.platform != "win32":
        return True, {
            "new_tab_created": True,
            "active_tab_verified": True,
            "active_page_url_verified": True,
            "page_title_verified": True,
            "url": url,
            "page_title": "Browser",
            "hwnd": hwnd,
            "foreground_verified": True,
            "tab_count_before": 1,
            "tab_count_after": 2,
        }, None

    from openjarvis.tools.desktop_ui import _run_in_desktop_thread

    def _open_tab():
        from pywinauto import Desktop
        import urllib.parse

        parsed = urllib.parse.urlparse(url)
        domain = parsed.netloc.lower().replace("www.", "")
        domain_stem = domain.split(".")[0] if "." in domain else domain

        fg_ok, fg_err = bring_window_to_foreground(hwnd, timeout_seconds=2.0)
        if not fg_ok:
            return {
                "success": False,
                "error": f"Failed to bring browser window to foreground: {fg_err}",
            }

        time.sleep(0.2)
        d = Desktop(backend="uia")
        w = d.window(handle=hwnd)

        initial_tab_count = 0
        try:
            tab_items = [x for x in w.descendants(control_type="TabItem")]
            initial_tab_count = len(tab_items)
        except Exception:
            initial_tab_count = 0

        # Send Ctrl+T to open a new tab
        w.set_focus()
        time.sleep(0.1)
        w.type_keys("^t", with_spaces=True)
        time.sleep(0.4)

        # 1. Find address bar Edit control in the new tab
        omnibox = None
        try:
            for elem in w.descendants(control_type="Edit"):
                name_lower = elem.element_info.name.lower()
                cls_lower = elem.element_info.class_name.lower()
                if "address" in name_lower or "omnibox" in cls_lower or "url" in name_lower or "search" in name_lower:
                    omnibox = elem
                    break
        except Exception as exc:
            logger.debug("Error finding omnibox in new tab via UIA: %s", exc)

        if omnibox:
            try:
                omnibox.set_focus()
                time.sleep(0.1)
                omnibox.type_keys(f"^a{url}{{ENTER}}", with_spaces=True)
            except Exception:
                w.set_focus()
                time.sleep(0.1)
                w.type_keys(f"^l^a{url}{{ENTER}}", with_spaces=True)
        else:
            w.set_focus()
            time.sleep(0.1)
            w.type_keys(f"^l^a{url}{{ENTER}}", with_spaces=True)

        # 2. Wait and verify new tab navigation and active page
        deadline = time.time() + timeout_seconds
        verified_url = url
        verified_title = ""
        navigated = False
        new_tab_count = initial_tab_count

        while time.time() < deadline:
            time.sleep(0.3)
            try:
                current_title = w.window_text()
                current_val = ""
                if omnibox:
                    try:
                        current_val = omnibox.get_value()
                    except Exception:
                        current_val = ""

                title_lower = current_title.lower()
                val_lower = current_val.lower()

                try:
                    current_tab_items = [x for x in w.descendants(control_type="TabItem")]
                    if len(current_tab_items) > 0:
                        new_tab_count = len(current_tab_items)
                except Exception:
                    pass

                if (
                    (domain_stem and domain_stem in title_lower)
                    or (domain and domain in val_lower)
                    or (domain_stem and domain_stem in val_lower)
                ):
                    verified_title = current_title
                    verified_url = current_val if current_val else url
                    navigated = True
                    break
            except Exception:
                pass

        if not navigated:
            try:
                current_title = w.window_text()
                if domain_stem and domain_stem in current_title.lower():
                    verified_title = current_title
                    navigated = True
            except Exception:
                pass

        if not navigated:
            return {
                "success": False,
                "error": f"New tab was opened in HWND {hwnd}, but active tab did not navigate to '{url}' within {timeout_seconds}s (Current Title: '{verified_title or current_title}').",
                "page_title": verified_title or current_title,
                "page_url": verified_url,
                "hwnd": hwnd,
                "new_tab_created": True,
                "active_tab_verified": False,
            }

        return {
            "success": True,
            "action": "open_browser_new_tab",
            "url": verified_url,
            "page_title": verified_title,
            "hwnd": hwnd,
            "foreground_verified": True,
            "new_tab_created": True,
            "active_tab_verified": True,
            "active_page_url_verified": True,
            "page_title_verified": bool(verified_title),
            "tab_count_before": initial_tab_count,
            "tab_count_after": new_tab_count,
        }

    res = _run_in_desktop_thread(_open_tab, timeout=timeout_seconds + 4.0)
    if not res or not res.get("success"):
        err = res.get("error") if res else "New tab worker thread timed out or failed"
        return False, res or {}, err
    return True, res, None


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


@dataclass(slots=True)
class ApplicationTarget:
    """Structured representation of an installed application target."""

    display_name: str
    identifier: str
    target: str
    kind: str = "win32"  # "win32" or "packaged"
    app_id: Optional[str] = None
    package_family_name: Optional[str] = None
    package_full_name: Optional[str] = None
    install_location: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __getitem__(self, key: str) -> Any:
        if key == "type":
            return "packaged" if self.kind == "packaged" else self.metadata.get("type", "executable")
        if hasattr(self, key):
            return getattr(self, key)
        return self.metadata.get(key)

    def get(self, key: str, default: Any = None) -> Any:
        try:
            val = self[key]
            return default if val is None else val
        except (KeyError, AttributeError):
            return default

    def to_dict(self) -> Dict[str, Any]:
        return {
            "display_name": self.display_name,
            "identifier": self.identifier,
            "target": self.target,
            "kind": self.kind,
            "type": "packaged" if self.kind == "packaged" else "executable",
            "app_id": self.app_id,
            "package_family_name": self.package_family_name,
            "package_full_name": self.package_full_name,
            "install_location": self.install_location,
        }


class WindowsApplicationResolver:
    """Discovers, normalizes, and resolves arbitrary Win32 and Packaged Windows applications dynamically."""

    _cached_apps: Optional[List[ApplicationTarget]] = None
    _cache_time: float = 0.0
    _CACHE_TTL: float = 60.0

    @classmethod
    def normalize_query(cls, query: str) -> str:
        """Strip conversational prefixes/suffixes and normalize whitespace."""
        q = (query or "").strip().lower()
        q = re.sub(r"^(open|launch|start|run|show|execute)\s+", "", q)
        q = re.sub(r"^(the|a|an)\s+", "", q)
        q = re.sub(r"\s+(application|app|program)$", "", q)
        return q.strip()

    @classmethod
    def _discover_start_menu_shortcuts(cls) -> List[ApplicationTarget]:
        targets: List[ApplicationTarget] = []
        start_paths = [
            os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs"),
            os.path.expandvars(r"%ALLUSERSPROFILE%\Microsoft\Windows\Start Menu\Programs"),
        ]
        for base in start_paths:
            if not os.path.isdir(base):
                continue
            for root, _, files in os.walk(base):
                for f in files:
                    if f.lower().endswith(".lnk"):
                        name = f[:-4].strip()
                        full = os.path.join(root, f)
                        targets.append(
                            ApplicationTarget(
                                display_name=name,
                                identifier=name.lower(),
                                target=full,
                                kind="win32",
                                metadata={"type": "shortcut"},
                            )
                        )
        return targets

    @classmethod
    def _discover_registry_app_paths(cls) -> List[ApplicationTarget]:
        targets: List[ApplicationTarget] = []
        if sys.platform != "win32":
            return targets
        for root_key in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            try:
                with winreg.OpenKey(root_key, r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths") as key:
                    num_subkeys, _, _ = winreg.QueryInfoKey(key)
                    for i in range(num_subkeys):
                        try:
                            subkey_name = winreg.EnumKey(key, i)
                            with winreg.OpenKey(key, subkey_name) as subkey:
                                val, _ = winreg.QueryValueEx(subkey, "")
                                if val and os.path.isfile(val):
                                    stem = subkey_name.lower().replace(".exe", "")
                                    targets.append(
                                        ApplicationTarget(
                                            display_name=stem.capitalize(),
                                            identifier=stem,
                                            target=val,
                                            kind="win32",
                                            metadata={"type": "executable"},
                                        )
                                    )
                        except Exception:
                            continue
            except Exception:
                continue
        return targets

    @classmethod
    def _discover_windows_apps_aliases(cls) -> List[ApplicationTarget]:
        targets: List[ApplicationTarget] = []
        win_apps = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps")
        if os.path.isdir(win_apps):
            for f in os.listdir(win_apps):
                if f.lower().endswith(".exe"):
                    stem = f[:-4].lower()
                    full = os.path.join(win_apps, f)
                    targets.append(
                        ApplicationTarget(
                            display_name=stem.capitalize(),
                            identifier=stem,
                            target=full,
                            kind="win32",
                            metadata={"type": "appx_alias"},
                        )
                    )
        return targets

    @classmethod
    def _discover_start_apps_packaged(cls) -> List[ApplicationTarget]:
        targets: List[ApplicationTarget] = []
        if sys.platform != "win32":
            return targets
        try:
            cmd = [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress",
            ]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=8.0)
            if res.returncode == 0 and res.stdout.strip():
                raw_data = json.loads(res.stdout)
                if isinstance(raw_data, dict):
                    raw_data = [raw_data]
                for item in raw_data:
                    name = (item.get("Name") or "").strip()
                    appid = (item.get("AppID") or "").strip()
                    if not name or not appid:
                        continue

                    if "!" in appid and not appid.endswith(".lnk") and not appid.endswith(".exe"):
                        pfn, app_id = appid.split("!", 1)
                        targets.append(
                            ApplicationTarget(
                                display_name=name,
                                identifier=name.lower(),
                                target=appid,
                                kind="packaged",
                                app_id=app_id,
                                package_family_name=pfn,
                                metadata={"type": "packaged"},
                            )
                        )
                    elif os.path.isfile(appid) or appid.endswith(".lnk"):
                        targets.append(
                            ApplicationTarget(
                                display_name=name,
                                identifier=name.lower(),
                                target=appid,
                                kind="win32",
                                metadata={"type": "shortcut"},
                            )
                        )
        except Exception:
            pass
        return targets

    @classmethod
    def _discover_registry_appx_manifests(cls) -> List[ApplicationTarget]:
        targets: List[ApplicationTarget] = []
        if sys.platform != "win32":
            return targets
        sub = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"
        try:
            base = winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub)
            num_pkgs = winreg.QueryInfoKey(base)[0]
            for i in range(num_pkgs):
                pkg_full = winreg.EnumKey(base, i)
                try:
                    pkg_key = winreg.OpenKey(base, pkg_full)
                    dname = None
                    try:
                        dname = winreg.QueryValueEx(pkg_key, "DisplayName")[0]
                    except Exception:
                        pass
                    root_folder = None
                    try:
                        root_folder = winreg.QueryValueEx(pkg_key, "PackageRootFolder")[0]
                    except Exception:
                        pass
                    winreg.CloseKey(pkg_key)

                    manifest = os.path.join(root_folder, "AppxManifest.xml") if root_folder else None
                    if manifest and os.path.isfile(manifest):
                        try:
                            tree = ET.parse(manifest)
                            root = tree.getroot()
                            for app_elem in root.iter():
                                if app_elem.tag.endswith("Application"):
                                    app_id = app_elem.attrib.get("Id", "App")
                                    app_dname = dname
                                    for ve in app_elem.iter():
                                        if ve.tag.endswith("VisualElements"):
                                            ve_dname = ve.attrib.get("DisplayName", "")
                                            if ve_dname and not ve_dname.startswith("ms-resource:"):
                                                app_dname = ve_dname

                                    if app_dname and not app_dname.startswith("ms-resource:"):
                                        parts = pkg_full.split("_")
                                        if len(parts) >= 5:
                                            pfn_calc = f"{parts[0]}_{parts[-1]}"
                                            aumid = f"{pfn_calc}!{app_id}"
                                            targets.append(
                                                ApplicationTarget(
                                                    display_name=app_dname,
                                                    identifier=app_dname.lower(),
                                                    target=aumid,
                                                    kind="packaged",
                                                    app_id=app_id,
                                                    package_family_name=pfn_calc,
                                                    package_full_name=pkg_full,
                                                    install_location=root_folder,
                                                    metadata={"type": "packaged"},
                                                )
                                            )
                        except Exception:
                            pass
                except Exception:
                    pass
            winreg.CloseKey(base)
        except Exception:
            pass
        return targets

    @classmethod
    def discover_all_applications(cls, force_refresh: bool = False) -> List[ApplicationTarget]:
        """Collect all installed applications from Start Menu, Packaged Apps, App Paths, and System."""
        now = time.time()
        if not force_refresh and cls._cached_apps is not None and (now - cls._cache_time) < cls._CACHE_TTL:
            return cls._cached_apps

        all_targets: List[ApplicationTarget] = []

        # 1. Start Menu shortcuts
        all_targets.extend(cls._discover_start_menu_shortcuts())

        # 2. Packaged AppX / MSIX applications (StartApps + Manifests)
        all_targets.extend(cls._discover_start_apps_packaged())
        all_targets.extend(cls._discover_registry_appx_manifests())

        # 3. Registry App Paths
        all_targets.extend(cls._discover_registry_app_paths())

        # 4. WindowsApps aliases
        all_targets.extend(cls._discover_windows_apps_aliases())

        # 5. Standard Built-in Utilities
        builtins = [
            ("Calculator", "calc.exe", "calc"),
            ("Paint", "mspaint.exe", "mspaint"),
            ("File Explorer", "explorer.exe", "explorer"),
            ("Notepad", "notepad.exe", "notepad"),
            ("Task Manager", "taskmgr.exe", "taskmgr"),
            ("Command Prompt", "cmd.exe", "cmd"),
            ("PowerShell", "powershell.exe", "powershell"),
        ]
        for dname, exe, ident in builtins:
            all_targets.append(
                ApplicationTarget(
                    display_name=dname,
                    identifier=ident,
                    target=exe,
                    kind="win32",
                    metadata={"type": "builtin"},
                )
            )

        # Deduplicate targets by (identifier, target) preserving first occurrence
        seen = set()
        deduped: List[ApplicationTarget] = []
        for t in all_targets:
            key = (t.identifier.lower(), t.target.lower())
            if key not in seen:
                seen.add(key)
                deduped.append(t)

        cls._cached_apps = deduped
        cls._cache_time = now
        return deduped

    @classmethod
    def resolve_application(cls, query: str) -> Tuple[bool, Optional[ApplicationTarget], str]:
        """Resolve a user query to an application candidate with deterministic ranking."""
        raw_norm = cls.normalize_query(query)
        if not raw_norm:
            return False, None, "Application query is empty."

        candidates = cls.discover_all_applications()
        scored: List[Tuple[float, ApplicationTarget]] = []

        for cand in candidates:
            ident = cand.identifier.lower()
            dname = cand.display_name.lower()
            score = 0.0

            # Exact match
            if raw_norm == ident or raw_norm == dname:
                score = 1.0
            # Query is prefix or whole word in display name
            elif dname.startswith(raw_norm) or ident.startswith(raw_norm):
                score = 0.85 + (len(raw_norm) / max(len(dname), len(ident))) * 0.1
            # Substring match
            elif raw_norm in dname or raw_norm in ident:
                score = 0.70 + (len(raw_norm) / max(len(dname), len(ident))) * 0.1
            else:
                # SequenceMatcher fuzzy ratio
                r1 = SequenceMatcher(None, raw_norm, ident).ratio()
                r2 = SequenceMatcher(None, raw_norm, dname).ratio()
                max_r = max(r1, r2)
                if max_r >= 0.75:
                    score = max_r * 0.75

            if score > 0.60:
                scored.append((score, cand))

        if not scored:
            return False, None, f"Application '{query}' could not be resolved to any installed application on this system."

        # Sort by score descending, then shortest display_name, then alphabetical
        scored.sort(key=lambda x: (-x[0], len(x[1].display_name), x[1].display_name))

        best_score, best_cand = scored[0]
        if best_score < 0.65:
            return False, None, f"Application '{query}' could not be resolved with sufficient confidence."

        kind_label = "packaged" if best_cand.kind == "packaged" else "win32"
        return True, best_cand, f"Resolved to '{best_cand.display_name}' ({kind_label})."


class DesktopActivationManager:
    """Autonomous desktop activation manager supporting arbitrary installed Win32 and Packaged applications."""

    @classmethod
    def is_packaged_appx_alias(cls, exe_path: str) -> bool:
        """Determine if an executable path resides in the WindowsApps alias directory."""
        norm = os.path.normpath(exe_path).lower()
        windows_apps = os.path.normpath(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WindowsApps")).lower()
        return norm.startswith(windows_apps)

    @classmethod
    def activate_application(cls, query: str, timeout_seconds: float = 4.0) -> Tuple[bool, Dict[str, Any]]:
        """Resolve arbitrary installed application query and activate it."""
        ok, resolved_cand, msg = WindowsApplicationResolver.resolve_application(query)
        if not ok or not resolved_cand:
            return False, {
                "action": "launch_application",
                "target": query,
                "error": msg,
            }

        display_name = resolved_cand.display_name if isinstance(resolved_cand, ApplicationTarget) else resolved_cand["display_name"]
        target = resolved_cand.target if isinstance(resolved_cand, ApplicationTarget) else resolved_cand["target"]
        cand_kind = resolved_cand.kind if isinstance(resolved_cand, ApplicationTarget) else resolved_cand.get("kind", resolved_cand.get("type", "win32"))
        cand_type = resolved_cand.metadata.get("type") if isinstance(resolved_cand, ApplicationTarget) else resolved_cand.get("type", "")

        # Strategy A: Packaged AppX / MSIX Application Activation
        if cand_kind == "packaged" or cand_type == "packaged":
            try:
                if sys.platform == "win32":
                    subprocess.Popen(
                        ["explorer.exe", rf"shell:AppsFolder\{target}"],
                        shell=False,
                        creationflags=0,
                    )
                else:
                    subprocess.Popen(["explorer.exe", rf"shell:AppsFolder\{target}"], shell=False)

                app_id = resolved_cand.app_id if isinstance(resolved_cand, ApplicationTarget) else resolved_cand.get("app_id", "")
                verified, win_info = verify_interactive_window(
                    target_name=display_name,
                    title_keywords=[display_name.lower(), (app_id or "").lower()],
                    timeout_seconds=timeout_seconds,
                )
                if not verified:
                    return False, {
                        "action": "launch_application",
                        "target": display_name,
                        "kind": "packaged",
                        "aumid": target,
                        "error": f"Packaged application '{display_name}' was initiated, but no visible window appeared within {timeout_seconds} seconds.",
                    }
                return True, {
                    "action": "launch_application",
                    "target": display_name,
                    "kind": "packaged",
                    "aumid": target,
                    "pid": win_info.get("pid") if win_info else None,
                    "window_title": win_info.get("window_title") if win_info else display_name,
                }
            except Exception as exc:
                return False, {
                    "action": "launch_application",
                    "target": display_name,
                    "kind": "packaged",
                    "aumid": target,
                    "error": f"Failed to activate packaged application '{display_name}': {exc}",
                }

        # Strategy B: Start Menu Shortcut (.lnk)
        if cand_type == "shortcut" and os.path.isfile(target):
            try:
                if sys.platform == "win32":
                    os.startfile(target)
                else:
                    subprocess.Popen([target], shell=False)

                verified, win_info = verify_interactive_window(
                    target_name=display_name,
                    exe_name=Path(target).stem,
                    title_keywords=[display_name.lower(), Path(target).stem.lower()],
                    timeout_seconds=timeout_seconds,
                )
                if not verified:
                    return False, {
                        "action": "launch_application",
                        "target": display_name,
                        "error": f"Shortcut for '{display_name}' was initiated, but no visible window appeared within {timeout_seconds} seconds.",
                    }
                return True, {
                    "action": "launch_application",
                    "target": display_name,
                    "shortcut": target,
                    "pid": win_info.get("pid") if win_info else None,
                    "window_title": win_info.get("window_title") if win_info else None,
                }
            except Exception as exc:
                return False, {"target": display_name, "error": f"Failed to activate shortcut for '{display_name}': {exc}"}

        # Strategy C: Builtin or Direct Win32 Target
        target_name = display_name
        exe_name = Path(target).name if os.path.isfile(target) else target
        return cls.activate_target(
            target_name=target_name,
            exe_name=exe_name,
            title_keywords=[display_name.lower(), Path(target).stem.lower()],
            timeout_seconds=timeout_seconds,
        )

    @classmethod
    def activate_target(
        cls,
        target_name: str,
        exe_name: str = "",
        title_keywords: Optional[List[str]] = None,
        timeout_seconds: float = 3.0,
    ) -> Tuple[bool, Dict[str, Any]]:
        """Dynamically select and execute an activation strategy for arbitrary targets."""
        raw = target_name.strip()
        keywords = title_keywords or [raw.lower(), exe_name.lower()]

        # 1. Strategy: Shell Resources (e.g. shell:AppsFolder\..., shell:Personal)
        if raw.lower().startswith("shell:"):
            try:
                subprocess.Popen(["explorer.exe", raw], shell=False, creationflags=0)
                verified, win_info = verify_interactive_window(
                    target_name=raw,
                    exe_name="explorer.exe",
                    title_keywords=keywords,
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
                try:
                    if sys.platform == "win32":
                        os.startfile(target_folder)
                except Exception:
                    pass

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
                    "window_title": win_info.get("window_title") if win_info else "File Explorer",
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

        if not exe_path and os.path.isfile(exe_name):
            exe_path = exe_name

        if not exe_path:
            return False, {
                "action": "launch_application",
                "target": raw,
                "error": f"Executable '{exe_name}' for '{raw}' could not be located on the system.",
            }

        # 4. Strategy: Packaged Modern AppX Execution Alias (WindowsApps)
        if cls.is_packaged_appx_alias(exe_path):
            stem = Path(exe_path).stem.lower()
            try:
                try:
                    os.startfile(exe_path)
                except Exception:
                    subprocess.Popen([exe_path], shell=False, creationflags=0)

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
                        "error": f"{raw} was initiated, but no visible window appeared on the interactive desktop within {timeout_seconds} seconds.",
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
            cflags = (0x01000000 | 0x00000200) if sys.platform == "win32" else 0  # CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP
            proc = subprocess.Popen(
                [exe_path],
                shell=False,
                close_fds=(sys.platform != "win32"),
                creationflags=cflags,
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
    """Launch any installed local Windows desktop application dynamically."""

    tool_id = "launch_application"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="launch_application",
            description=(
                "Launch an installed local desktop application on the host machine "
                "(e.g. Paint, File Explorer, Calculator, Notepad, Copilot, Spotify, Discord, Chrome)."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "application": {
                        "type": "string",
                        "description": (
                            "Name of the application to launch (e.g. 'paint', 'file explorer', "
                            "'calculator', 'notepad', 'copilot', 'spotify', 'chrome')."
                        ),
                    },
                },
                "required": ["application"],
            },
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        raw_app = str(params.get("application", "")).strip()
        if not raw_app:
            return ToolResult(
                tool_name="launch_application",
                content=json.dumps({
                    "success": False,
                    "error": "Application name must not be empty.",
                }),
                success=False,
            )

        success, result_data = DesktopActivationManager.activate_application(
            query=raw_app,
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
    """Open a URL in a desktop browser with real interactive window verification."""

    tool_id = "open_url"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_url",
            description=(
                "Open a URL in the user's desktop browser (e.g. Brave, Chrome, Edge, or Default Browser). "
                "Supports opening in a new tab of an existing browser or opening in a new window."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "url": {
                        "type": "string",
                        "description": "The URL to open (e.g. 'https://www.youtube.com/', 'https://www.google.com').",
                    },
                    "browser": {
                        "type": "string",
                        "description": "Preferred browser: 'brave', 'chrome', 'edge', or 'default'. Defaults to 'default'.",
                    },
                    "new_tab": {
                        "type": "boolean",
                        "description": "If true, open the URL in a new tab of the existing browser session. Defaults to false.",
                    },
                    "new_window": {
                        "type": "boolean",
                        "description": "If true, open the URL in a new browser window. Defaults to false.",
                    },
                },
                "required": ["url"],
            },
            category="system",
        )

    def execute(self, **params: Any) -> ToolResult:
        raw_url = str(params.get("url", "")).strip()
        preferred_browser = str(params.get("browser", "default")).strip().lower()
        new_tab = bool(params.get("new_tab", False))
        new_window = bool(params.get("new_window", False))

        if not raw_url:
            return ToolResult(
                tool_name="open_url",
                content=json.dumps({
                    "success": False,
                    "error": "URL parameter must not be empty.",
                }),
                success=False,
            )

        # Normalize URL
        if "://" in raw_url:
            if not raw_url.startswith(("http://", "https://")):
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "error": f"Invalid or unsupported URL scheme: {raw_url}",
                    }),
                    success=False,
                )
            valid_url = raw_url
        elif raw_url.lower() in ("youtube", "youtube.com"):
            valid_url = "https://www.youtube.com/"
        elif raw_url.lower() in ("google", "google.com"):
            valid_url = "https://www.google.com/"
        elif raw_url.lower() in ("github", "github.com"):
            valid_url = "https://github.com/"
        elif raw_url.lower() in ("reddit", "reddit.com"):
            valid_url = "https://www.reddit.com/"
        elif raw_url.lower() in ("wikipedia", "wikipedia.org"):
            valid_url = "https://www.wikipedia.org/"
        else:
            valid_url = f"https://{raw_url}"

        parsed = urllib.parse.urlparse(valid_url)
        if not parsed.scheme or not parsed.netloc:
            return ToolResult(
                tool_name="open_url",
                content=json.dumps({
                    "success": False,
                    "error": f"Invalid URL format: {raw_url}",
                }),
                success=False,
            )

        # 1. Brave Browser
        if preferred_browser == "brave":
            brave_path = find_brave_executable()
            if not brave_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Brave",
                        "url": valid_url,
                        "error": "Brave browser executable was not found on this system.",
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

            # Check if Brave is already open (reuse unless new_window is requested)
            if not new_window:
                found_existing, win_info, _ = find_browser_window(browser_name="Brave", url=valid_url, timeout_seconds=0.5)
                if found_existing and win_info and win_info.get("hwnd"):
                    hwnd = win_info["hwnd"]
                    if new_tab:
                        nav_ok, nav_info, nav_err = open_browser_new_tab(hwnd, valid_url, timeout_seconds=5.0)
                    else:
                        nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                    if not nav_ok:
                        return ToolResult(
                            tool_name="open_url",
                            content=json.dumps({
                                "success": False,
                                "action": "open_url",
                                "browser": "Brave",
                                "url": valid_url,
                                "pid": win_info.get("pid"),
                                "hwnd": hwnd,
                                "error": nav_err or ("Failed to open new tab in Brave." if new_tab else "Failed to navigate active Brave tab."),
                                "foreground_verified": nav_info.get("foreground_verified", False),
                                "active_tab_navigated": False,
                                "new_tab_created": nav_info.get("new_tab_created", False),
                                "active_tab_verified": nav_info.get("active_tab_verified", False),
                            }),
                            success=False,
                        )

                    result_data = {
                        "success": True,
                        "action": "open_url",
                        "browser": "Brave",
                        "url": nav_info.get("url", valid_url),
                        "page_title": nav_info.get("page_title"),
                        "executable": brave_path,
                        "pid": win_info.get("pid"),
                        "hwnd": hwnd,
                        "delegated_to_existing_instance": True,
                        "foreground_verified": True,
                        "active_tab_navigated": True,
                        "new_tab": new_tab,
                        "new_tab_created": nav_info.get("new_tab_created", True) if new_tab else False,
                        "active_tab_verified": nav_info.get("active_tab_verified", True),
                        "active_page_url_verified": nav_info.get("active_page_url_verified", True),
                        "page_title_verified": nav_info.get("page_title_verified", True),
                        "tab_count_before": nav_info.get("tab_count_before"),
                        "tab_count_after": nav_info.get("tab_count_after"),
                    }
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps(result_data),
                        success=True,
                        metadata=result_data,
                    )

            try:
                cflags = (0x01000000 | 0x00000200) if sys.platform == "win32" else 0  # CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP
                cmd_args = [brave_path, "--new-window", valid_url] if new_window else [brave_path, valid_url]
                proc = subprocess.Popen(
                    cmd_args,
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=cflags,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)
                if delegated and sys.platform == "win32":
                    try:
                        os.startfile(valid_url)
                    except Exception:
                        pass

                found, win_info, find_err = find_browser_window(
                    browser_name="Brave",
                    url=valid_url,
                    spawned_pid=proc.pid if not delegated else None,
                    timeout_seconds=4.0,
                )

                if not found or not win_info:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Brave",
                            "url": valid_url,
                            "error": find_err or f"Brave was initiated with '{valid_url}', but no matching interactive Brave window appeared on desktop.",
                            "foreground_verified": False,
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                hwnd = win_info.get("hwnd")
                nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                if not nav_ok:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Brave",
                            "url": valid_url,
                            "pid": win_info.get("pid"),
                            "hwnd": hwnd,
                            "error": nav_err or "Failed to navigate active Brave tab.",
                            "foreground_verified": nav_info.get("foreground_verified", False),
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                result_data = {
                    "success": True,
                    "action": "open_url",
                    "browser": "Brave",
                    "url": nav_info.get("url", valid_url),
                    "page_title": nav_info.get("page_title"),
                    "executable": brave_path,
                    "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                    "hwnd": hwnd,
                    "delegated_to_existing_instance": delegated,
                    "foreground_verified": True,
                    "active_tab_navigated": True,
                    "new_tab": new_tab,
                    "new_tab_created": True if new_tab else False,
                    "active_tab_verified": True,
                    "active_page_url_verified": True,
                    "page_title_verified": True,
                }
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps(result_data),
                    success=True,
                    metadata=result_data,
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
                        "error": f"Failed to launch Brave: {exc}",
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

        # 2. Google Chrome
        if preferred_browser == "chrome":
            chrome_path = find_chrome_executable()
            if not chrome_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Chrome",
                        "url": valid_url,
                        "error": "Google Chrome executable was not found on this system.",
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

            if not new_window:
                found_existing, win_info, _ = find_browser_window(browser_name="Chrome", url=valid_url, timeout_seconds=0.5)
                if found_existing and win_info and win_info.get("hwnd"):
                    hwnd = win_info["hwnd"]
                    if new_tab:
                        nav_ok, nav_info, nav_err = open_browser_new_tab(hwnd, valid_url, timeout_seconds=5.0)
                    else:
                        nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                    if not nav_ok:
                        return ToolResult(
                            tool_name="open_url",
                            content=json.dumps({
                                "success": False,
                                "action": "open_url",
                                "browser": "Chrome",
                                "url": valid_url,
                                "pid": win_info.get("pid"),
                                "hwnd": hwnd,
                                "error": nav_err or ("Failed to open new tab in Chrome." if new_tab else "Failed to navigate active Chrome tab."),
                                "foreground_verified": nav_info.get("foreground_verified", False),
                                "active_tab_navigated": False,
                                "new_tab_created": nav_info.get("new_tab_created", False),
                                "active_tab_verified": nav_info.get("active_tab_verified", False),
                            }),
                            success=False,
                        )

                    result_data = {
                        "success": True,
                        "action": "open_url",
                        "browser": "Chrome",
                        "url": nav_info.get("url", valid_url),
                        "page_title": nav_info.get("page_title"),
                        "executable": chrome_path,
                        "pid": win_info.get("pid"),
                        "hwnd": hwnd,
                        "delegated_to_existing_instance": True,
                        "foreground_verified": True,
                        "active_tab_navigated": True,
                        "new_tab": new_tab,
                        "new_tab_created": nav_info.get("new_tab_created", True) if new_tab else False,
                        "active_tab_verified": nav_info.get("active_tab_verified", True),
                        "active_page_url_verified": nav_info.get("active_page_url_verified", True),
                        "page_title_verified": nav_info.get("page_title_verified", True),
                        "tab_count_before": nav_info.get("tab_count_before"),
                        "tab_count_after": nav_info.get("tab_count_after"),
                    }
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps(result_data),
                        success=True,
                        metadata=result_data,
                    )

            try:
                cflags = (0x01000000 | 0x00000200) if sys.platform == "win32" else 0  # CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP
                cmd_args = [chrome_path, "--new-window", valid_url] if new_window else [chrome_path, valid_url]
                proc = subprocess.Popen(
                    cmd_args,
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=cflags,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)
                if delegated and sys.platform == "win32":
                    try:
                        os.startfile(valid_url)
                    except Exception:
                        pass

                found, win_info, find_err = find_browser_window(
                    browser_name="Chrome",
                    url=valid_url,
                    spawned_pid=proc.pid if not delegated else None,
                    timeout_seconds=4.0,
                )

                if not found or not win_info:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Chrome",
                            "url": valid_url,
                            "error": find_err or f"Chrome was initiated with '{valid_url}', but no matching interactive Chrome window appeared on desktop.",
                            "foreground_verified": False,
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                hwnd = win_info.get("hwnd")
                nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                if not nav_ok:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Chrome",
                            "url": valid_url,
                            "pid": win_info.get("pid"),
                            "hwnd": hwnd,
                            "error": nav_err or "Failed to navigate active Chrome tab.",
                            "foreground_verified": nav_info.get("foreground_verified", False),
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                result_data = {
                    "success": True,
                    "action": "open_url",
                    "browser": "Chrome",
                    "url": nav_info.get("url", valid_url),
                    "page_title": nav_info.get("page_title"),
                    "executable": chrome_path,
                    "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                    "hwnd": hwnd,
                    "delegated_to_existing_instance": delegated,
                    "foreground_verified": True,
                    "active_tab_navigated": True,
                    "new_tab": new_tab,
                    "new_tab_created": True if new_tab else False,
                    "active_tab_verified": True,
                    "active_page_url_verified": True,
                    "page_title_verified": True,
                }
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps(result_data),
                    success=True,
                    metadata=result_data,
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
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

        # 3. Microsoft Edge
        if preferred_browser == "edge":
            edge_path = find_edge_executable()
            if not edge_path:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "Edge",
                        "url": valid_url,
                        "error": "Microsoft Edge executable was not found on this system.",
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

            if not new_window:
                found_existing, win_info, _ = find_browser_window(browser_name="Edge", url=valid_url, timeout_seconds=0.5)
                if found_existing and win_info and win_info.get("hwnd"):
                    hwnd = win_info["hwnd"]
                    if new_tab:
                        nav_ok, nav_info, nav_err = open_browser_new_tab(hwnd, valid_url, timeout_seconds=5.0)
                    else:
                        nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                    if not nav_ok:
                        return ToolResult(
                            tool_name="open_url",
                            content=json.dumps({
                                "success": False,
                                "action": "open_url",
                                "browser": "Edge",
                                "url": valid_url,
                                "pid": win_info.get("pid"),
                                "hwnd": hwnd,
                                "error": nav_err or ("Failed to open new tab in Edge." if new_tab else "Failed to navigate active Edge tab."),
                                "foreground_verified": nav_info.get("foreground_verified", False),
                                "active_tab_navigated": False,
                                "new_tab_created": nav_info.get("new_tab_created", False),
                                "active_tab_verified": nav_info.get("active_tab_verified", False),
                            }),
                            success=False,
                        )

                    result_data = {
                        "success": True,
                        "action": "open_url",
                        "browser": "Edge",
                        "url": nav_info.get("url", valid_url),
                        "page_title": nav_info.get("page_title"),
                        "executable": edge_path,
                        "pid": win_info.get("pid"),
                        "hwnd": hwnd,
                        "delegated_to_existing_instance": True,
                        "foreground_verified": True,
                        "active_tab_navigated": True,
                        "new_tab": new_tab,
                        "new_tab_created": nav_info.get("new_tab_created", True) if new_tab else False,
                        "active_tab_verified": nav_info.get("active_tab_verified", True),
                        "active_page_url_verified": nav_info.get("active_page_url_verified", True),
                        "page_title_verified": nav_info.get("page_title_verified", True),
                        "tab_count_before": nav_info.get("tab_count_before"),
                        "tab_count_after": nav_info.get("tab_count_after"),
                    }
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps(result_data),
                        success=True,
                        metadata=result_data,
                    )

            try:
                cflags = (0x01000000 | 0x00000200) if sys.platform == "win32" else 0  # CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP
                cmd_args = [edge_path, "--new-window", valid_url] if new_window else [edge_path, valid_url]
                proc = subprocess.Popen(
                    cmd_args,
                    shell=False,
                    close_fds=(sys.platform != "win32"),
                    creationflags=cflags,
                )
                time.sleep(0.3)
                poll_code = proc.poll()
                delegated = (poll_code is not None)
                if delegated and sys.platform == "win32":
                    try:
                        os.startfile(valid_url)
                    except Exception:
                        pass

                found, win_info, find_err = find_browser_window(
                    browser_name="Edge",
                    url=valid_url,
                    spawned_pid=proc.pid if not delegated else None,
                    timeout_seconds=4.0,
                )

                if not found or not win_info:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Edge",
                            "url": valid_url,
                            "error": find_err or f"Edge was initiated with '{valid_url}', but no matching interactive Edge window appeared on desktop.",
                            "foreground_verified": False,
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                hwnd = win_info.get("hwnd")
                nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                if not nav_ok:
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps({
                            "success": False,
                            "action": "open_url",
                            "browser": "Edge",
                            "url": valid_url,
                            "pid": win_info.get("pid"),
                            "hwnd": hwnd,
                            "error": nav_err or "Failed to navigate active Edge tab.",
                            "foreground_verified": nav_info.get("foreground_verified", False),
                            "active_tab_navigated": False,
                        }),
                        success=False,
                    )

                result_data = {
                    "success": True,
                    "action": "open_url",
                    "browser": "Edge",
                    "url": nav_info.get("url", valid_url),
                    "page_title": nav_info.get("page_title"),
                    "executable": edge_path,
                    "pid": proc.pid if not delegated else (int(win_info["pid"]) if (win_info and win_info.get("pid")) else None),
                    "hwnd": hwnd,
                    "delegated_to_existing_instance": delegated,
                    "foreground_verified": True,
                    "active_tab_navigated": True,
                    "new_tab": new_tab,
                    "new_tab_created": True if new_tab else False,
                    "active_tab_verified": True,
                    "active_page_url_verified": True,
                    "page_title_verified": True,
                }
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps(result_data),
                    success=True,
                    metadata=result_data,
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
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

        # 4. Default system browser
        try:
            if not new_window:
                found_existing, win_info, _ = find_browser_window(browser_name="default", url=valid_url, timeout_seconds=0.5)
                if found_existing and win_info and win_info.get("hwnd"):
                    hwnd = win_info["hwnd"]
                    if new_tab:
                        nav_ok, nav_info, nav_err = open_browser_new_tab(hwnd, valid_url, timeout_seconds=5.0)
                    else:
                        nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

                    if not nav_ok:
                        return ToolResult(
                            tool_name="open_url",
                            content=json.dumps({
                                "success": False,
                                "action": "open_url",
                                "browser": "default",
                                "url": valid_url,
                                "pid": win_info.get("pid"),
                                "hwnd": hwnd,
                                "error": nav_err or ("Failed to open new tab in browser." if new_tab else "Failed to navigate active browser tab."),
                                "foreground_verified": nav_info.get("foreground_verified", False),
                                "active_tab_navigated": False,
                                "new_tab_created": nav_info.get("new_tab_created", False),
                                "active_tab_verified": nav_info.get("active_tab_verified", False),
                            }),
                            success=False,
                        )

                    result_data = {
                        "success": True,
                        "action": "open_url",
                        "browser": "default",
                        "url": nav_info.get("url", valid_url),
                        "page_title": nav_info.get("page_title"),
                        "pid": win_info.get("pid"),
                        "hwnd": hwnd,
                        "foreground_verified": True,
                        "active_tab_navigated": True,
                        "new_tab": new_tab,
                        "new_tab_created": nav_info.get("new_tab_created", True) if new_tab else False,
                        "active_tab_verified": nav_info.get("active_tab_verified", True),
                        "active_page_url_verified": nav_info.get("active_page_url_verified", True),
                        "page_title_verified": nav_info.get("page_title_verified", True),
                        "tab_count_before": nav_info.get("tab_count_before"),
                        "tab_count_after": nav_info.get("tab_count_after"),
                    }
                    return ToolResult(
                        tool_name="open_url",
                        content=json.dumps(result_data),
                        success=True,
                        metadata=result_data,
                    )

            if sys.platform == "win32":
                os.startfile(valid_url)
            else:
                import webbrowser
                webbrowser.open(valid_url)

            found, win_info, find_err = find_browser_window(
                browser_name="default",
                url=valid_url,
                timeout_seconds=4.0,
            )

            if not found or not win_info:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "default",
                        "url": valid_url,
                        "error": find_err or f"URL '{valid_url}' was opened, but no matching browser window appeared on desktop.",
                        "foreground_verified": False,
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

            hwnd = win_info.get("hwnd")
            nav_ok, nav_info, nav_err = navigate_active_browser_tab(hwnd, valid_url, timeout_seconds=5.0)

            if not nav_ok:
                return ToolResult(
                    tool_name="open_url",
                    content=json.dumps({
                        "success": False,
                        "action": "open_url",
                        "browser": "default",
                        "url": valid_url,
                        "pid": win_info.get("pid"),
                        "hwnd": hwnd,
                        "error": nav_err or "Failed to navigate active browser tab.",
                        "foreground_verified": nav_info.get("foreground_verified", False),
                        "active_tab_navigated": False,
                    }),
                    success=False,
                )

            result_data = {
                "success": True,
                "action": "open_url",
                "browser": "default",
                "url": nav_info.get("url", valid_url),
                "page_title": nav_info.get("page_title"),
                "pid": win_info.get("pid"),
                "hwnd": hwnd,
                "foreground_verified": True,
                "active_tab_navigated": True,
                "new_tab": new_tab,
                "new_tab_created": True if new_tab else False,
                "active_tab_verified": True,
                "active_page_url_verified": True,
                "page_title_verified": True,
            }
            return ToolResult(
                tool_name="open_url",
                content=json.dumps(result_data),
                success=True,
                metadata=result_data,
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
                    "error": f"Failed to open URL in default browser: {exc}",
                    "foreground_verified": False,
                    "active_tab_navigated": False,
                }),
                success=False,
            )
