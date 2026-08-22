"""Unit tests for Generic Windows Desktop UI Automation Subsystem."""

import json
import sys
from unittest.mock import MagicMock, patch
import pytest

import openjarvis.tools  # noqa: F401
from openjarvis.core.registry import ToolRegistry
from openjarvis.tools.desktop_ui import (
    DesktopClickTool,
    DesktopInspectTool,
    DesktopPressTool,
    DesktopTypeTool,
    _find_target_window,
    _resolve_control_deterministically,
    _extract_element_dict,
)


class FakeElementInfo:
    def __init__(self, control_type="Button"):
        self.control_type = control_type


class FakeRect:
    def __init__(self, left=10, top=20, right=110, bottom=70):
        self.left = left
        self.top = top
        self.right = right
        self.bottom = bottom

    def width(self):
        return self.right - self.left

    def height(self):
        return self.bottom - self.top


class FakeControl:
    def __init__(
        self,
        name="OK",
        auto_id="okBtn",
        control_type="Button",
        class_name="ButtonClass",
        is_enabled=True,
        is_visible=True,
        value="",
    ):
        self._name = name
        self._auto_id = auto_id
        self.element_info = FakeElementInfo(control_type)
        self._class_name = class_name
        self._is_enabled = is_enabled
        self._is_visible = is_visible
        self._value = value
        self.clicked = 0
        self.double_clicked = 0
        self.typed_text = ""

    def window_text(self):
        return self.typed_text if self.typed_text else self._name

    def automation_id(self):
        return self._auto_id

    def class_name(self):
        return self._class_name

    def is_enabled(self):
        return self._is_enabled

    def is_visible(self):
        return self._is_visible

    def rectangle(self):
        return FakeRect()

    def get_value(self):
        return self._value

    def set_focus(self):
        pass

    def click_input(self):
        if not self._is_enabled:
            raise RuntimeError("Cannot click disabled control")
        self.clicked += 1

    def double_click_input(self):
        self.double_clicked += 1

    def set_text(self, text):
        self._value = text
        self.typed_text = text

    def type_keys(self, text, with_spaces=True):
        self._value = text
        self.typed_text = text


class FakeWindow:
    def __init__(self, title="TestApp", class_name="TestClass", descendants=None):
        self._title = title
        self._class_name = class_name
        self._descendants = descendants or []

    def window_text(self):
        return self._title

    def class_name(self):
        return self._class_name

    def set_focus(self):
        pass

    def descendants(self, depth=None):
        return self._descendants

    def type_keys(self, text, with_spaces=True):
        pass


@pytest.fixture
def sample_window():
    controls = [
        FakeControl(name="Submit", auto_id="submitBtn", control_type="Button"),
        FakeControl(name="Cancel", auto_id="cancelBtn", control_type="Button"),
        FakeControl(name="Duplicate", auto_id="dupBtn1", control_type="Button"),
        FakeControl(name="Duplicate", auto_id="dupBtn2", control_type="Button"),
        FakeControl(name="Disabled", auto_id="disabledBtn", control_type="Button", is_enabled=False),
        FakeControl(name="Username", auto_id="userEdit", control_type="Edit", value="admin"),
        FakeControl(name="Status", auto_id="statusText", control_type="Text", value="Ready"),
    ]
    return FakeWindow(title="Sample Application", descendants=controls)


# ==============================================================================
# UNIT TESTS
# ==============================================================================

def test_tool_registration():
    """Verify all four tools are registered in ToolRegistry."""
    import importlib
    import openjarvis.tools.desktop_ui

    try:
        importlib.reload(openjarvis.tools.desktop_ui)
    except ValueError:
        pass
    assert ToolRegistry.contains("desktop_inspect")
    assert ToolRegistry.contains("desktop_click")
    assert ToolRegistry.contains("desktop_type")
    assert ToolRegistry.contains("desktop_press")


def test_deterministic_resolution_by_auto_id(sample_window):
    """Test resolution by exact automation_id."""
    elem, err, candidates = _resolve_control_deterministically(
        sample_window,
        automation_id="submitBtn",
    )
    assert err is None
    assert elem is not None
    assert elem.automation_id() == "submitBtn"


def test_deterministic_resolution_by_exact_name(sample_window):
    """Test resolution by exact accessible name."""
    elem, err, candidates = _resolve_control_deterministically(
        sample_window,
        name="Cancel",
    )
    assert err is None
    assert elem is not None
    assert elem.window_text() == "Cancel"


def test_deterministic_resolution_control_missing(sample_window):
    """Test resolution returns truthful failure when control does not exist."""
    elem, err, candidates = _resolve_control_deterministically(
        sample_window,
        automation_id="nonexistentBtn",
    )
    assert elem is None
    assert "No control found" in err


def test_deterministic_resolution_ambiguous(sample_window):
    """Test resolution returns ambiguity error and candidates when duplicate names match."""
    elem, err, candidates = _resolve_control_deterministically(
        sample_window,
        name="Duplicate",
    )
    assert elem is None
    assert "Ambiguous target" in err
    assert len(candidates) == 2


def test_desktop_inspect_success(sample_window):
    """Test desktop_inspect tool returns structured control tree."""
    tool = DesktopInspectTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            mock_d = MagicMock()
            mock_d.window.return_value = sample_window
            MockDesktop.return_value = mock_d

            res = tool.execute(window_title="Sample Application")
            assert res.success is True
            data = json.loads(res.content)
            assert data["success"] is True
            assert data["window"]["title"] == "Sample Application"
            assert data["total_returned"] == len(sample_window.descendants())


def test_desktop_inspect_bounded(sample_window):
    """Test desktop_inspect respects max_elements bounding."""
    tool = DesktopInspectTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            mock_d = MagicMock()
            mock_d.window.return_value = sample_window
            MockDesktop.return_value = mock_d

            res = tool.execute(window_title="Sample Application", max_elements=3)
            assert res.success is True
            data = json.loads(res.content)
            assert data["total_returned"] == 3


def test_desktop_inspect_window_missing():
    """Test desktop_inspect returns failure when window is not found."""
    tool = DesktopInspectTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(None, None)):
        res = tool.execute(window_title="NonexistentApp")
        assert res.success is False
        data = json.loads(res.content)
        assert "not found" in data["error"]


def test_desktop_click_success(sample_window):
    """Test desktop_click successfully invokes target control."""
    tool = DesktopClickTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            mock_d = MagicMock()
            mock_d.window.return_value = sample_window
            MockDesktop.return_value = mock_d

            res = tool.execute(window_title="Sample Application", automation_id="submitBtn")
            assert res.success is True
            data = json.loads(res.content)
            assert data["success"] is True
            assert data["action"] == "click"
            assert data["target"]["automation_id"] == "submitBtn"


def test_desktop_click_disabled_control(sample_window):
    """Test desktop_click refuses to click a disabled control and returns truthful failure."""
    tool = DesktopClickTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            mock_d = MagicMock()
            mock_d.window.return_value = sample_window
            MockDesktop.return_value = mock_d

            res = tool.execute(window_title="Sample Application", automation_id="disabledBtn")
            assert res.success is False
            data = json.loads(res.content)
            assert "disabled" in data["error"]


def test_desktop_type_success(sample_window):
    """Test desktop_type writes text and verifies value."""
    tool = DesktopTypeTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            mock_d = MagicMock()
            mock_d.window.return_value = sample_window
            MockDesktop.return_value = mock_d

            res = tool.execute(
                window_title="Sample Application",
                automation_id="userEdit",
                text="new_username",
                clear_first=True,
            )
            assert res.success is True
            data = json.loads(res.content)
            assert data["success"] is True
            assert data["typed_text"] == "new_username"
            assert data["verified_value"] == "new_username"


def test_desktop_type_invalid_args():
    """Test desktop_type handles None/missing text parameter."""
    tool = DesktopTypeTool()
    res = tool.execute(text=None)
    assert res.success is False
    data = json.loads(res.content)
    assert "Missing or invalid 'text'" in data["error"]


def test_desktop_press_success():
    """Test desktop_press sends valid keystrokes."""
    tool = DesktopPressTool()
    with patch("openjarvis.tools.desktop_ui._find_target_window", return_value=(1234, "Sample Application")):
        with patch("pywinauto.Desktop") as MockDesktop:
            with patch("pywinauto.keyboard.send_keys") as mock_send_keys:
                mock_d = MagicMock()
                MockDesktop.return_value = mock_d

                res = tool.execute(window_title="Sample Application", key="Enter")
                assert res.success is True
                data = json.loads(res.content)
                assert data["key"] == "Enter"
                mock_send_keys.assert_called_once_with("{ENTER}", pause=0.05)


def test_desktop_press_invalid_key():
    """Test desktop_press rejects unsupported key combinations."""
    tool = DesktopPressTool()
    res = tool.execute(key="InvalidSuperKey+XYZ123")
    assert res.success is False
    data = json.loads(res.content)
    assert "Unsupported key" in data["error"]
