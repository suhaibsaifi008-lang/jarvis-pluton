"""Generic Windows Native Desktop UI Automation Subsystem.

Provides semantic, accessibility-driven UI automation for native Windows
applications (Win32, AppX/MSIX, XAML Islands, and shell windows) using Windows
UI Automation (UIA).
"""

from __future__ import annotations

import ctypes
import json
import logging
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from openjarvis.core.registry import ToolRegistry
from openjarvis.core.types import ToolResult
from openjarvis.tools._stubs import BaseTool, ToolSpec
from openjarvis.tools.app_launcher import list_interactive_windows

logger = logging.getLogger(__name__)

# Allowed keyboard keys for desktop_press validation
_ALLOWED_SPECIAL_KEYS = {
    "enter", "return", "tab", "space", "backspace", "delete", "escape", "esc",
    "up", "down", "left", "right", "home", "end", "pageup", "pagedown",
    "f1", "f2", "f3", "f4", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}

_MODIFIERS = {"ctrl", "control", "alt", "shift", "win", "windows"}


def _run_in_desktop_thread(func, timeout: float = 10.0) -> Any:
    """Execute a function inside a dedicated worker thread attached to the interactive desktop."""
    if sys.platform != "win32":
        return func()

    result = [None]
    error = [None]

    def _target():
        try:
            user32 = ctypes.windll.user32
            hdesk = user32.OpenInputDesktop(0, False, 0x01FF)
            if hdesk:
                user32.SetThreadDesktop(hdesk)
                user32.CloseDesktop(hdesk)
            result[0] = func()
        except Exception as exc:
            error[0] = exc

    thread = threading.Thread(target=_target, daemon=True)
    thread.start()
    thread.join(timeout=timeout)

    if thread.is_alive():
        raise TimeoutError(f"Desktop UI operation timed out after {timeout} seconds")

    if error[0] is not None:
        raise error[0]

    return result[0]


def _find_target_window(
    window_title: str = "",
    handle: int = 0,
    pid: int = 0,
) -> Tuple[Optional[int], Optional[str]]:
    """Find target window HWND and title from handle, title query, or foreground window."""
    if sys.platform != "win32":
        return None, None

    user32 = ctypes.windll.user32

    # 1. By direct HWND
    if handle > 0 and user32.IsWindow(handle):
        tbuf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(handle, tbuf, 256)
        return handle, tbuf.value

    # 2. By PID or Title Query from list_interactive_windows()
    windows = list_interactive_windows()
    if pid > 0:
        for w in windows:
            if w.get("pid") == pid:
                return w["hwnd"], w["title"]

    if window_title:
        title_lower = window_title.strip().lower()
        # Exact match first
        for w in windows:
            if w["title"].strip().lower() == title_lower:
                return w["hwnd"], w["title"]
        # Substring match second
        for w in windows:
            if title_lower in w["title"].lower():
                return w["hwnd"], w["title"]

    # 3. Default to active foreground window if no specific target requested
    if not window_title and not handle and not pid:
        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd and user32.IsWindow(fg_hwnd):
            tbuf = ctypes.create_unicode_buffer(256)
            user32.GetWindowTextW(fg_hwnd, tbuf, 256)
            return fg_hwnd, tbuf.value

    return None, None


def _extract_element_dict(elem: Any) -> Dict[str, Any]:
    """Extract semantic metadata dictionary from a pywinauto UIA wrapper element."""
    try:
        name = elem.window_text() or ""
    except Exception:
        name = ""

    try:
        auto_id = elem.automation_id() or ""
    except Exception:
        auto_id = ""

    try:
        ctrl_type = elem.element_info.control_type or ""
    except Exception:
        ctrl_type = ""

    try:
        class_name = elem.class_name() or ""
    except Exception:
        class_name = ""

    try:
        is_enabled = bool(elem.is_enabled())
    except Exception:
        is_enabled = True

    try:
        is_visible = bool(elem.is_visible())
    except Exception:
        is_visible = True

    try:
        rect = elem.rectangle()
        rect_dict = {
            "left": rect.left,
            "top": rect.top,
            "right": rect.right,
            "bottom": rect.bottom,
            "width": rect.width(),
            "height": rect.height(),
        }
    except Exception:
        rect_dict = {}

    try:
        val = elem.get_value() if hasattr(elem, "get_value") else ""
    except Exception:
        val = ""

    return {
        "name": name,
        "automation_id": auto_id,
        "control_type": ctrl_type,
        "class_name": class_name,
        "is_enabled": is_enabled,
        "is_visible": is_visible,
        "rectangle": rect_dict,
        "value": val or "",
    }


def _resolve_control_deterministically(
    window_elem: Any,
    automation_id: str = "",
    name: str = "",
    control_type: str = "",
    class_name: str = "",
) -> Tuple[Optional[Any], Optional[str], List[Dict[str, Any]]]:
    """Resolve a target control using deterministic precedence:

    1. automation_id
    2. exact name
    3. control_type + exact name
    4. class_name + exact name
    5. bounded safe substring name/auto_id/class_name
    6. semantic searchbox / edit match

    Returns (resolved_element, error_message, candidates_list).
    """
    descendants = window_elem.descendants()
    if not descendants:
        return None, "Target window contains no accessible UI controls", []

    aid_query = automation_id.strip()
    name_query = name.strip()
    ctype_query = control_type.strip()
    cls_query = class_name.strip()

    # Step 1: Match by automation_id
    if aid_query:
        matches = [d for d in descendants if d.automation_id() == aid_query]
        if len(matches) == 1:
            return matches[0], None, []
        if len(matches) > 1:
            candidates = [_extract_element_dict(m) for m in matches]
            return None, f"Ambiguous target: multiple controls matched automation_id='{aid_query}'", candidates

    # Step 2: Match by exact name
    if name_query:
        matches = [d for d in descendants if d.window_text() == name_query]
        if ctype_query:
            matches = [m for m in matches if m.element_info.control_type.lower() == ctype_query.lower()]
        if cls_query:
            matches = [m for m in matches if cls_query.lower() in m.class_name().lower()]

        if len(matches) == 1:
            return matches[0], None, []
        if len(matches) > 1:
            candidates = [_extract_element_dict(m) for m in matches]
            return None, f"Ambiguous target: multiple controls matched name='{name_query}'", candidates

    # Step 3: Match by class_name alone if requested
    if cls_query and not name_query and not aid_query:
        matches = [d for d in descendants if cls_query.lower() in d.class_name().lower()]
        if ctype_query:
            matches = [m for m in matches if m.element_info.control_type.lower() == ctype_query.lower()]
        if len(matches) == 1:
            return matches[0], None, []
        if len(matches) > 1:
            # If multiple match, prefer interactive controls
            interactive = [m for m in matches if m.element_info.control_type in ("Edit", "ComboBox", "Button")]
            if len(interactive) == 1:
                return interactive[0], None, []
            candidates = [_extract_element_dict(m) for m in matches[:10]]
            return None, f"Ambiguous target: multiple controls matched class_name='{cls_query}' ({len(matches)} found)", candidates

    # Step 4: Match by control_type alone if requested and unique
    if ctype_query and not name_query and not aid_query and not cls_query:
        matches = [d for d in descendants if d.element_info.control_type.lower() == ctype_query.lower()]
        if len(matches) == 1:
            return matches[0], None, []
        if len(matches) > 1:
            candidates = [_extract_element_dict(m) for m in matches[:10]]
            return None, f"Ambiguous target: multiple controls matched control_type='{ctype_query}' ({len(matches)} found)", candidates

    # Step 5: Substring matching for name, automation_id, or class_name
    query = (name_query or aid_query or cls_query).lower()
    if query:
        matches = [
            d for d in descendants
            if query in (d.window_text() or "").lower()
            or query in (d.automation_id() or "").lower()
            or query in (d.class_name() or "").lower()
        ]
        if ctype_query:
            matches = [m for m in matches if m.element_info.control_type.lower() == ctype_query.lower()]

        if len(matches) == 1:
            return matches[0], None, []
        if len(matches) > 1:
            # If query is search/searchbox, prioritize input fields (ComboBox, Edit)
            if query in ("search", "searchbar", "searchbox", "search field", "search input"):
                inputs = [m for m in matches if m.element_info.control_type in ("Edit", "ComboBox")]
                if len(inputs) == 1:
                    return inputs[0], None, []
            candidates = [_extract_element_dict(m) for m in matches[:10]]
            return None, f"Ambiguous target: multiple controls matched substring query '{query}' ({len(matches)} found)", candidates

    return None, f"No control found matching criteria (automation_id={aid_query!r}, name={name_query!r}, control_type={ctype_query!r}, class_name={cls_query!r})", []


# ==============================================================================
# TOOL 1: DesktopInspectTool
# ==============================================================================

@ToolRegistry.register("desktop_inspect")
class DesktopInspectTool(BaseTool):
    """Inspect the accessible UI control hierarchy of a native Windows application."""

    tool_id = "desktop_inspect"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_inspect",
            description=(
                "Inspect the accessible UI control tree of a target native Windows application or visible desktop browser (e.g. Brave, Chrome, Notepad, Calculator). "
                "Returns structured information including automation IDs, names, control types, values, classes, and states for controls in the window. "
                "Use this to inspect visible controls and web page elements inside the user's browser before clicking or typing."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "window_title": {
                        "type": "string",
                        "description": "Title or partial title of the target window (e.g. 'Calculator', 'Notepad', 'Brave'). If omitted, uses active foreground window.",
                    },
                    "handle": {
                        "type": "integer",
                        "description": "Optional explicit HWND handle of the window.",
                    },
                    "max_depth": {
                        "type": "integer",
                        "description": "Maximum tree depth to inspect (default: 10, max: 25).",
                    },
                    "max_elements": {
                        "type": "integer",
                        "description": "Maximum number of control elements to return (default: 60, max: 120).",
                    },
                    "control_type": {
                        "type": "string",
                        "description": "Optional filter by control type (e.g. 'Button', 'Text', 'Edit', 'ComboBox', 'Document').",
                    },
                },
            },
            category="desktop",
            cost_estimate=0.0,
            latency_estimate=0.05,
        )

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult(
                tool_name="desktop_inspect",
                content=json.dumps({"error": "desktop_inspect is supported on Windows only"}),
                success=False,
            )

        window_title = str(params.get("window_title", "") or "").strip()
        handle = int(params.get("handle", 0) or 0)
        max_depth = min(max(int(params.get("max_depth", 10) or 10), 1), 25)
        max_elements = min(max(int(params.get("max_elements", 60) or 60), 1), 120)
        filter_type = str(params.get("control_type", "") or "").strip().lower()

        try:
            def _inspect():
                from pywinauto import Desktop

                hwnd, title = _find_target_window(window_title=window_title, handle=handle)
                if not hwnd:
                    return {
                        "success": False,
                        "error": f"Target window not found (query: window_title={window_title!r}, handle={handle})",
                    }

                desktop = Desktop(backend="uia")
                win = desktop.window(handle=hwnd)
                win.set_focus()

                elements: List[Dict[str, Any]] = []
                # If depth is deep (default), fetch all descendants to reach web document and input elements
                if max_depth >= 6:
                    descendants = win.descendants()
                else:
                    descendants = win.descendants(depth=max_depth)

                for d in descendants:
                    if len(elements) >= max_elements:
                        break
                    ed = _extract_element_dict(d)
                    if filter_type and ed["control_type"].lower() != filter_type:
                        continue
                    # Skip empty unnamed structural containers
                    if not ed["name"] and not ed["automation_id"] and not ed.get("class_name") and ed["control_type"] in ("Pane", "Group", "Custom"):
                        continue
                    elements.append(ed)

                return {
                    "success": True,
                    "window": {"handle": hwnd, "title": title, "class": win.class_name()},
                    "total_returned": len(elements),
                    "elements": elements,
                }

            res = _run_in_desktop_thread(_inspect, timeout=8.0)
            return ToolResult(
                tool_name="desktop_inspect",
                content=json.dumps(res, indent=2),
                success=res.get("success", False),
            )
        except Exception as exc:
            logger.exception("desktop_inspect failed")
            return ToolResult(
                tool_name="desktop_inspect",
                content=json.dumps({"error": f"desktop_inspect failed: {exc}"}),
                success=False,
            )


# ==============================================================================
# TOOL 2: DesktopClickTool
# ==============================================================================

@ToolRegistry.register("desktop_click")
class DesktopClickTool(BaseTool):
    """Click or invoke a native Windows UI control identified semantically."""

    tool_id = "desktop_click"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_click",
            description=(
                "Click or invoke a UI control (button, menu item, tab, link, or input element) inside a native Windows application or visible desktop browser (e.g. Brave). "
                "Target controls semantically by automation_id, name, control_type, or class_name."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "window_title": {
                        "type": "string",
                        "description": "Title or partial title of the target window (e.g. 'Brave', 'Calculator'). If omitted, uses active window.",
                    },
                    "automation_id": {
                        "type": "string",
                        "description": "Automation ID of the control to click (e.g. 'num2Button', 'equalButton').",
                    },
                    "name": {
                        "type": "string",
                        "description": "Accessible name or text of the control (e.g. 'Search', 'Two', 'Close').",
                    },
                    "control_type": {
                        "type": "string",
                        "description": "Control type filter (e.g. 'Button', 'MenuItem', 'TabItem', 'Hyperlink').",
                    },
                    "class_name": {
                        "type": "string",
                        "description": "Optional class name of the control.",
                    },
                    "double_click": {
                        "type": "boolean",
                        "description": "Perform a double click instead of single click (default: false).",
                    },
                },
            },
            category="desktop",
            cost_estimate=0.0,
            latency_estimate=0.05,
        )

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult(
                tool_name="desktop_click",
                content=json.dumps({"error": "desktop_click is supported on Windows only"}),
                success=False,
            )

        window_title = str(params.get("window_title", "") or "").strip()
        automation_id = str(params.get("automation_id", "") or "").strip()
        name = str(params.get("name", "") or "").strip()
        control_type = str(params.get("control_type", "") or "").strip()
        class_name = str(params.get("class_name", "") or "").strip()
        double_click = bool(params.get("double_click", False))

        if not automation_id and not name and not control_type and not class_name:
            return ToolResult(
                tool_name="desktop_click",
                content=json.dumps({"error": "Must specify at least one of automation_id, name, control_type, or class_name"}),
                success=False,
            )

        try:
            def _click():
                from pywinauto import Desktop

                hwnd, title = _find_target_window(window_title=window_title)
                if not hwnd:
                    return {
                        "success": False,
                        "error": f"Target window not found (window_title={window_title!r})",
                    }

                desktop = Desktop(backend="uia")
                win = desktop.window(handle=hwnd)
                win.set_focus()
                time.sleep(0.1)

                target_elem, err, candidates = _resolve_control_deterministically(
                    win,
                    automation_id=automation_id,
                    name=name,
                    control_type=control_type,
                    class_name=class_name,
                )

                if err or target_elem is None:
                    return {
                        "success": False,
                        "error": err or "Control not found",
                        "candidates": candidates,
                    }

                if not target_elem.is_enabled():
                    return {
                        "success": False,
                        "error": f"Target control is disabled ({_extract_element_dict(target_elem)})",
                    }

                # Perform click
                if double_click:
                    target_elem.double_click_input()
                else:
                    target_elem.click_input()

                time.sleep(0.15)
                return {
                    "success": True,
                    "action": "double_click" if double_click else "click",
                    "window_title": title,
                    "target": _extract_element_dict(target_elem),
                }

            res = _run_in_desktop_thread(_click, timeout=8.0)
            return ToolResult(
                tool_name="desktop_click",
                content=json.dumps(res, indent=2),
                success=res.get("success", False),
            )
        except Exception as exc:
            logger.exception("desktop_click failed")
            return ToolResult(
                tool_name="desktop_click",
                content=json.dumps({"error": f"desktop_click failed: {exc}"}),
                success=False,
            )


# ==============================================================================
# TOOL 3: DesktopTypeTool
# ==============================================================================

@ToolRegistry.register("desktop_type")
class DesktopTypeTool(BaseTool):
    """Type or set text in an editable native Windows UI control with verification."""

    tool_id = "desktop_type"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_type",
            description=(
                "Type or set text in an editable UI control (search box, text field, address bar, document) inside a native Windows application or visible desktop browser (e.g. Brave). "
                "Target controls semantically by automation_id, name, control_type, or class_name. Verifies the typed value upon completion."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "The text string to type/set in the control.",
                    },
                    "window_title": {
                        "type": "string",
                        "description": "Title or partial title of the target window (e.g. 'Brave', 'Notepad').",
                    },
                    "automation_id": {
                        "type": "string",
                        "description": "Automation ID of the target edit control.",
                    },
                    "name": {
                        "type": "string",
                        "description": "Accessible name or placeholder of the target edit control (e.g. 'Search', 'Search YouTube').",
                    },
                    "control_type": {
                        "type": "string",
                        "description": "Control type (e.g. 'Edit', 'ComboBox', 'Document').",
                    },
                    "class_name": {
                        "type": "string",
                        "description": "Optional class name of the target edit control (e.g. 'ytSearchboxComponentInput').",
                    },
                    "clear_first": {
                        "type": "boolean",
                        "description": "Whether to clear existing text before typing (default: false).",
                    },
                },
                "required": ["text"],
            },
            category="desktop",
            cost_estimate=0.0,
            latency_estimate=0.05,
        )

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult(
                tool_name="desktop_type",
                content=json.dumps({"error": "desktop_type is supported on Windows only"}),
                success=False,
            )

        text = params.get("text")
        if text is None or not isinstance(text, str):
            return ToolResult(
                tool_name="desktop_type",
                content=json.dumps({"error": "Missing or invalid 'text' parameter"}),
                success=False,
            )

        window_title = str(params.get("window_title", "") or "").strip()
        automation_id = str(params.get("automation_id", "") or "").strip()
        name = str(params.get("name", "") or "").strip()
        control_type = str(params.get("control_type", "") or "").strip()
        class_name = str(params.get("class_name", "") or "").strip()
        clear_first = bool(params.get("clear_first", False))

        try:
            def _type():
                from pywinauto import Desktop

                hwnd, title = _find_target_window(window_title=window_title)
                if not hwnd:
                    return {
                        "success": False,
                        "error": f"Target window not found (window_title={window_title!r})",
                    }

                desktop = Desktop(backend="uia")
                win = desktop.window(handle=hwnd)
                win.set_focus()
                time.sleep(0.1)

                target_elem = None
                # If specific control target provided, resolve it
                if automation_id or name or control_type or class_name:
                    target_elem, err, candidates = _resolve_control_deterministically(
                        win,
                        automation_id=automation_id,
                        name=name,
                        control_type=control_type,
                        class_name=class_name,
                    )
                    if err or target_elem is None:
                        return {
                            "success": False,
                            "error": err or "Control not found",
                            "candidates": candidates,
                        }
                else:
                    # Look for the primary editable control in the window
                    for d in win.descendants():
                        if d.element_info.control_type in ("Edit", "ComboBox", "Document"):
                            target_elem = d
                            break
                    if target_elem is None:
                        # Fallback to focused control
                        target_elem = win

                if target_elem is not None and not target_elem.is_enabled():
                    return {
                        "success": False,
                        "error": f"Target edit control is disabled ({_extract_element_dict(target_elem)})",
                    }

                # Try ValuePattern set_text or type_keys
                if target_elem is not None:
                    target_elem.set_focus()
                    if clear_first:
                        try:
                            target_elem.set_text("")
                        except Exception:
                            target_elem.type_keys("^a{BACKSPACE}")

                    try:
                        target_elem.set_text(text)
                    except Exception:
                        target_elem.type_keys(text, with_spaces=True)
                else:
                    win.type_keys(text, with_spaces=True)

                time.sleep(0.15)
                # Verify read-back value if available
                verified_value = ""
                if target_elem is not None:
                    try:
                        verified_value = target_elem.window_text() or (target_elem.get_value() if hasattr(target_elem, "get_value") else "")
                    except Exception:
                        verified_value = ""

                return {
                    "success": True,
                    "action": "type",
                    "window_title": title,
                    "typed_text": text,
                    "verified_value": verified_value,
                }

            res = _run_in_desktop_thread(_type, timeout=8.0)
            return ToolResult(
                tool_name="desktop_type",
                content=json.dumps(res, indent=2),
                success=res.get("success", False),
            )
        except Exception as exc:
            logger.exception("desktop_type failed")
            return ToolResult(
                tool_name="desktop_type",
                content=json.dumps({"error": f"desktop_type failed: {exc}"}),
                success=False,
            )


# ==============================================================================
# TOOL 4: DesktopPressTool
# ==============================================================================

@ToolRegistry.register("desktop_press")
class DesktopPressTool(BaseTool):
    """Send bounded keyboard keystrokes or shortcuts to the focused native Windows application."""

    tool_id = "desktop_press"

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="desktop_press",
            description=(
                "Send a keyboard key or shortcut to the active or specified native Windows application or visible desktop browser (e.g. Brave). "
                "Supports standard keys (e.g. 'Enter', 'Tab', 'Escape', 'Backspace') and shortcuts (e.g. 'ctrl+s', 'alt+f4', 'ctrl+t', 'ctrl+w')."
            ),
            parameters={
                "type": "object",
                "properties": {
                    "key": {
                        "type": "string",
                        "description": "Key or shortcut to send (e.g. 'Enter', 'Tab', 'Escape', 'ctrl+s', 'alt+f4').",
                    },
                    "window_title": {
                        "type": "string",
                        "description": "Title of the target window to focus before pressing. If omitted, uses active window.",
                    },
                },
                "required": ["key"],
            },
            category="desktop",
            cost_estimate=0.0,
            latency_estimate=0.05,
        )

    def execute(self, **params: Any) -> ToolResult:
        if sys.platform != "win32":
            return ToolResult(
                tool_name="desktop_press",
                content=json.dumps({"error": "desktop_press is supported on Windows only"}),
                success=False,
            )

        key = params.get("key")
        if not key or not isinstance(key, str):
            return ToolResult(
                tool_name="desktop_press",
                content=json.dumps({"error": "Missing or invalid 'key' parameter"}),
                success=False,
            )

        window_title = str(params.get("window_title", "") or "").strip()
        key_str = key.strip()

        # Validate shortcut/key format
        parts = [p.strip().lower() for p in key_str.replace("+", " ").split()]
        if not parts:
            return ToolResult(
                tool_name="desktop_press",
                content=json.dumps({"error": "Empty key specification"}),
                success=False,
            )

        for p in parts:
            if p not in _MODIFIERS and p not in _ALLOWED_SPECIAL_KEYS and len(p) != 1:
                return ToolResult(
                    tool_name="desktop_press",
                    content=json.dumps({"error": f"Unsupported key or modifier: {p!r}"}),
                    success=False,
                )

        try:
            def _press():
                from pywinauto import Desktop
                from pywinauto.keyboard import send_keys

                hwnd, title = _find_target_window(window_title=window_title)
                if not hwnd:
                    return {
                        "success": False,
                        "error": f"Target window not found (window_title={window_title!r})",
                    }

                desktop = Desktop(backend="uia")
                win = desktop.window(handle=hwnd)
                win.set_focus()
                time.sleep(0.1)

                # Format for pywinauto send_keys
                formatted_keys = []
                for p in parts:
                    if p in ("ctrl", "control"):
                        formatted_keys.append("^")
                    elif p == "alt":
                        formatted_keys.append("%")
                    elif p == "shift":
                        formatted_keys.append("+")
                    elif p in ("enter", "return"):
                        formatted_keys.append("{ENTER}")
                    elif p == "tab":
                        formatted_keys.append("{TAB}")
                    elif p in ("esc", "escape"):
                        formatted_keys.append("{ESC}")
                    elif p == "backspace":
                        formatted_keys.append("{BACKSPACE}")
                    elif p == "delete":
                        formatted_keys.append("{DELETE}")
                    elif p == "space":
                        formatted_keys.append("{SPACE}")
                    elif p in ("up", "down", "left", "right"):
                        formatted_keys.append(f"{{{p.upper()}}}")
                    elif p.startswith("f") and p[1:].isdigit():
                        formatted_keys.append(f"{{{p.upper()}}}")
                    else:
                        formatted_keys.append(p)

                key_sequence = "".join(formatted_keys)
                send_keys(key_sequence, pause=0.05)
                time.sleep(0.1)

                return {
                    "success": True,
                    "action": "press",
                    "key": key_str,
                    "window_title": title,
                }

            res = _run_in_desktop_thread(_press, timeout=5.0)
            return ToolResult(
                tool_name="desktop_press",
                content=json.dumps(res, indent=2),
                success=res.get("success", False),
            )
        except Exception as exc:
            logger.exception("desktop_press failed")
            return ToolResult(
                tool_name="desktop_press",
                content=json.dumps({"error": f"desktop_press failed: {exc}"}),
                success=False,
            )


__all__ = [
    "DesktopInspectTool",
    "DesktopClickTool",
    "DesktopTypeTool",
    "DesktopPressTool",
]
