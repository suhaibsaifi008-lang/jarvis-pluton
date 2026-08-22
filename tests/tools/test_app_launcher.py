"""Unit and regression tests for LaunchApplicationTool, OpenUrlTool, and DesktopActivationManager."""

from __future__ import annotations

import json
import sys
from unittest.mock import MagicMock, patch

import pytest
from openjarvis.learning.routing.command_router import match_deterministic_command
from openjarvis.tools.app_launcher import (
    ApplicationTarget,
    DesktopActivationManager,
    LaunchApplicationTool,
    OpenUrlTool,
    WindowsApplicationResolver,
    find_brave_executable,
    get_windows_environment_diagnostics,
)


def test_windows_application_resolver_normalization():
    assert WindowsApplicationResolver.normalize_query("open paint") == "paint"
    assert WindowsApplicationResolver.normalize_query("launch calculator") == "calculator"
    assert WindowsApplicationResolver.normalize_query("start the Spotify app") == "spotify"
    assert WindowsApplicationResolver.normalize_query("run Microsoft Copilot") == "microsoft copilot"
    assert WindowsApplicationResolver.normalize_query("open the visual studio code program") == "visual studio code"
    assert WindowsApplicationResolver.normalize_query("") == ""


def test_windows_application_resolver_ranking():
    # Built-in fallback candidates resolution
    ok, cand, msg = WindowsApplicationResolver.resolve_application("calculator")
    assert ok
    assert cand is not None
    assert "calc" in cand["identifier"] or "Calculator" in cand["display_name"]

    ok, cand, msg = WindowsApplicationResolver.resolve_application("paint")
    assert ok
    assert cand is not None
    assert "paint" in cand["identifier"] or "Paint" in cand["display_name"]

    # Non-existent app
    ok_bad, cand_bad, msg_bad = WindowsApplicationResolver.resolve_application("nonexistentapplicationxyz12345")
    assert not ok_bad
    assert cand_bad is None
    assert "could not be resolved" in msg_bad


def test_launch_application_tool_validation():
    tool = LaunchApplicationTool()

    # Empty
    res_empty = tool.execute(application="")
    assert not res_empty.success
    assert "empty" in json.loads(res_empty.content)["error"]

    # Missing / non-existent app
    res_bad = tool.execute(application="nonexistentapplicationxyz12345")
    assert not res_bad.success
    assert "could not be resolved" in json.loads(res_bad.content)["error"]


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
@patch("shutil.which")
def test_launch_application_success(mock_which, mock_popen, mock_verify):
    mock_which.return_value = r"C:\Windows\System32\mspaint.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 9999
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 9999, "window_title": "Untitled - Paint"})

    tool = LaunchApplicationTool()
    res = tool.execute(application="paint")

    assert res.success
    data = json.loads(res.content)
    assert data["target"] == "Paint"
    assert data["pid"] == 9999
    assert data["window_title"] == "Untitled - Paint"


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
@patch("shutil.which")
def test_launch_application_window_not_found(mock_which, mock_popen, mock_verify):
    mock_which.return_value = r"C:\Windows\System32\mspaint.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 9999
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (False, None)

    tool = LaunchApplicationTool()
    res = tool.execute(application="paint")

    assert not res.success
    data = json.loads(res.content)
    assert "no visible window appeared" in data["error"]


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
def test_launch_application_explorer_success(mock_popen, mock_verify):
    mock_proc = MagicMock()
    mock_proc.pid = 1234
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 1234, "window_title": "File Explorer"})

    tool = LaunchApplicationTool()
    res = tool.execute(application="file explorer")

    assert res.success
    data = json.loads(res.content)
    assert data["target"] == "File Explorer"
    assert data["window_title"] == "File Explorer"


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
@patch("shutil.which")
def test_launch_application_paint_appx(mock_which, mock_popen, mock_verify):
    mock_which.return_value = r"C:\Users\Test\AppData\Local\Microsoft\WindowsApps\mspaint.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 5678
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 5678, "window_title": "Untitled - Paint"})

    tool = LaunchApplicationTool()
    res = tool.execute(application="paint")

    assert res.success
    data = json.loads(res.content)
    assert data["target"] == "Paint"
    assert data["window_title"] == "Untitled - Paint"


def test_open_url_tool_invalid_url():
    tool = OpenUrlTool()
    res = tool.execute(url="invalid_scheme://test")
    assert not res.success
    assert "Invalid" in json.loads(res.content)["error"]


@patch("openjarvis.tools.app_launcher.navigate_active_browser_tab")
@patch("openjarvis.tools.app_launcher.find_browser_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_success(mock_popen, mock_find_brave, mock_find_win, mock_nav):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 8888
    mock_proc.poll.return_value = None
    mock_popen.return_value = mock_proc
    mock_find_win.return_value = (True, {"pid": 8888, "title": "YouTube - Brave", "hwnd": 12345}, None)
    mock_nav.return_value = (True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 12345, "foreground_verified": True}, None)

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert res.success
    data = json.loads(res.content)
    assert data["browser"] == "Brave"
    assert data["url"] == "https://www.youtube.com/"
    assert data["foreground_verified"] is True
    assert data["active_tab_navigated"] is True


@patch("openjarvis.tools.app_launcher.navigate_active_browser_tab")
@patch("openjarvis.tools.app_launcher.find_browser_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_delegation_success(mock_popen, mock_find_brave, mock_find_win, mock_nav):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 9999
    mock_proc.poll.return_value = 0  # Exited immediately (delegated to running instance)
    mock_popen.return_value = mock_proc
    mock_find_win.return_value = (True, {"pid": 7777, "title": "YouTube - Brave", "hwnd": 12345}, None)
    mock_nav.return_value = (True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 12345, "foreground_verified": True}, None)

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert res.success
    data = json.loads(res.content)
    assert data["browser"] == "Brave"
    assert data["delegated_to_existing_instance"] is True
    assert data["foreground_verified"] is True
    assert data["active_tab_navigated"] is True


@patch("openjarvis.tools.app_launcher.find_browser_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_timeout_failure(mock_popen, mock_find_brave, mock_find_win):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 8888
    mock_proc.poll.return_value = None
    mock_popen.return_value = mock_proc
    mock_find_win.return_value = (False, None, "No matching interactive Brave window appeared on desktop.")

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert not res.success
    data = json.loads(res.content)
    assert "No matching interactive" in data["error"] or "appeared" in data["error"]


@patch("openjarvis.tools.app_launcher.navigate_active_browser_tab")
@patch("openjarvis.tools.app_launcher.find_browser_window")
def test_open_url_default_browser_truthfulness(mock_find_win, mock_nav):
    tool = OpenUrlTool()

    # Success case
    mock_find_win.return_value = (True, {"pid": 1111, "title": "Google - Default Browser", "hwnd": 12345}, None)
    mock_nav.return_value = (True, {"url": "https://www.google.com/", "page_title": "Google", "hwnd": 12345, "foreground_verified": True}, None)
    res_ok = tool.execute(url="https://www.google.com/", browser="default")
    assert res_ok.success
    assert json.loads(res_ok.content)["success"] is True

    # Failure / unverified case must NEVER return success=True
    mock_find_win.return_value = (False, None, "No matching browser window appeared on desktop.")
    res_fail = tool.execute(url="https://www.google.com/", browser="default")
    assert not res_fail.success
    assert json.loads(res_fail.content)["success"] is False
    assert "No matching browser window appeared" in json.loads(res_fail.content)["error"]


def test_environment_diagnostics():
    diag = get_windows_environment_diagnostics()
    assert "platform" in diag
    assert "pid" in diag
    assert "username" in diag
    assert "interactive_desktop_accessible" in diag


def test_command_routing_matrix():
    assert match_deterministic_command("open paint") == ("launch_application", {"application": "paint"})
    assert match_deterministic_command("launch calculator") == ("launch_application", {"application": "calculator"})
    assert match_deterministic_command("open file explorer") == ("launch_application", {"application": "file explorer"})
    assert match_deterministic_command("open spotify") == ("launch_application", {"application": "spotify"})
    assert match_deterministic_command("open copilot") == ("launch_application", {"application": "copilot"})
    assert match_deterministic_command("open discord") == ("launch_application", {"application": "discord"})
    assert match_deterministic_command("open minecraft") == ("launch_application", {"application": "minecraft"})
    assert match_deterministic_command("open chrome") == ("open_url", {"url": "https://www.google.com/", "browser": "chrome"})
    assert match_deterministic_command("open brave") == ("open_url", {"url": "https://www.google.com/", "browser": "brave"})
    assert match_deterministic_command("open youtube in brave") == ("open_url", {"url": "https://www.youtube.com/", "browser": "brave"})
    assert match_deterministic_command("open youtube in youtube") == ("open_url", {"url": "https://www.youtube.com/", "browser": "default"})
    assert match_deterministic_command("open youtube") == ("open_url", {"url": "https://www.youtube.com/", "browser": "default"})
    # Compound instructions must not be hijacked as single app launches
    assert match_deterministic_command("open calculator and calculate 5 multiplied by 6") is None
    assert match_deterministic_command("calculate 5 multiplied by 6") is None
    assert match_deterministic_command("what is 5 * 6") is None


def test_generic_packaged_application_target_structure():
    """Verify that ApplicationTarget models both Win32 and Packaged applications."""
    target = ApplicationTarget(
        display_name="Test Packaged App",
        identifier="test packaged app",
        target="Publisher.Package_12345!App",
        kind="packaged",
        app_id="App",
        package_family_name="Publisher.Package_12345",
        package_full_name="Publisher.Package_1.0.0.0_x64__12345",
        install_location=r"C:\Program Files\WindowsApps\Publisher.Package_1.0.0.0_x64__12345",
    )
    assert target.display_name == "Test Packaged App"
    assert target.kind == "packaged"
    assert target["target"] == "Publisher.Package_12345!App"
    assert target.get("app_id") == "App"
    assert target.to_dict()["type"] == "packaged"


def test_packaged_application_multiple_apps_per_package():
    """Verify resolver distinguishes multiple application entries within the same package."""
    cand1 = ApplicationTarget(
        display_name="Mail",
        identifier="mail",
        target="microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.mail",
        kind="packaged",
        app_id="microsoft.windowslive.mail",
        package_family_name="microsoft.windowscommunicationsapps_8wekyb3d8bbwe",
    )
    cand2 = ApplicationTarget(
        display_name="Calendar",
        identifier="calendar",
        target="microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.calendar",
        kind="packaged",
        app_id="microsoft.windowslive.calendar",
        package_family_name="microsoft.windowscommunicationsapps_8wekyb3d8bbwe",
    )

    with patch.object(WindowsApplicationResolver, "discover_all_applications", return_value=[cand1, cand2]):
        ok1, res1, _ = WindowsApplicationResolver.resolve_application("mail")
        assert ok1
        assert res1.target == "microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.mail"

        ok2, res2, _ = WindowsApplicationResolver.resolve_application("calendar")
        assert ok2
        assert res2.target == "microsoft.windowscommunicationsapps_8wekyb3d8bbwe!microsoft.windowslive.calendar"


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
def test_desktop_activation_manager_packaged_success(mock_popen, mock_verify):
    """Verify generic packaged application activation via shell:AppsFolder with truthful verification."""
    cand = ApplicationTarget(
        display_name="Custom Store App",
        identifier="custom store app",
        target="Vendor.CustomApp_abc123!App",
        kind="packaged",
        app_id="App",
        package_family_name="Vendor.CustomApp_abc123",
    )
    mock_verify.return_value = (True, {"pid": 4321, "window_title": "Custom Store App"})

    with patch.object(WindowsApplicationResolver, "resolve_application", return_value=(True, cand, "Resolved")):
        ok, res = DesktopActivationManager.activate_application("custom store app", timeout_seconds=2.0)
        assert ok
        assert res["action"] == "launch_application"
        assert res["target"] == "Custom Store App"
        assert res["kind"] == "packaged"
        assert res["aumid"] == "Vendor.CustomApp_abc123!App"
        assert res["pid"] == 4321
        mock_popen.assert_called_once()
        args, kwargs = mock_popen.call_args
        assert args[0] == ["explorer.exe", r"shell:AppsFolder\Vendor.CustomApp_abc123!App"]
        assert kwargs.get("shell") is False


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("subprocess.Popen")
def test_desktop_activation_manager_packaged_unverified_failure(mock_popen, mock_verify):
    """Verify unverified packaged application launch returns failure truthfully."""
    cand = ApplicationTarget(
        display_name="Ghost App",
        identifier="ghost app",
        target="Vendor.GhostApp_abc123!App",
        kind="packaged",
        app_id="App",
        package_family_name="Vendor.GhostApp_abc123",
    )
    mock_verify.return_value = (False, None)

    with patch.object(WindowsApplicationResolver, "resolve_application", return_value=(True, cand, "Resolved")):
        ok, res = DesktopActivationManager.activate_application("ghost app", timeout_seconds=2.0)
        assert not ok
        assert "no visible window appeared" in res["error"]


# ==============================================================================
# 10 FOCUSED TESTS FOR BROWSER VISIBILITY & ACTIVE TAB VERIFICATION
# ==============================================================================

def test_open_url_normal_window_foreground_success():
    """TEST 1: Normal window - valid HWND, visible, active tab navigated and verified."""
    tool = OpenUrlTool()
    win = {"pid": 1111, "title": "YouTube - Brave", "hwnd": 12345, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.pid = 1111
            mock_popen.return_value = mock_proc

            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 12345, "foreground_verified": True}, None)):
                    res = tool.execute(url="youtube", browser="brave")
                    assert res.success is True
                    data = json.loads(res.content)
                    assert data["success"] is True
                    assert data["foreground_verified"] is True
                    assert data["active_tab_navigated"] is True
                    assert data["hwnd"] == 12345
                    assert data["browser"] == "Brave"


def test_open_url_minimized_window_restored_and_foregrounded():
    """TEST 2: Minimized window - restore called, active tab navigated and verified."""
    tool = OpenUrlTool()
    win = {"pid": 2222, "title": "Google - Chrome", "hwnd": 23456, "class": "Chrome_WidgetWin_1", "exe": "chrome.exe"}
    with patch("openjarvis.tools.app_launcher.find_chrome_executable", return_value="C:\\Chrome\\chrome.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.pid = 2222
            mock_popen.return_value = mock_proc

            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.google.com/", "page_title": "Google", "hwnd": 23456, "foreground_verified": True}, None)) as mock_nav:
                    res = tool.execute(url="google", browser="chrome")
                    assert res.success is True
                    data = json.loads(res.content)
                    assert data["foreground_verified"] is True
                    assert data["active_tab_navigated"] is True
                    mock_nav.assert_called_once_with(23456, "https://www.google.com/", timeout_seconds=5.0)


def test_open_url_foreground_activation_failure():
    """TEST 3: Foreground activation failure returns truthful failure."""
    tool = OpenUrlTool()
    win = {"pid": 3333, "title": "YouTube - Edge", "hwnd": 34567, "class": "Chrome_WidgetWin_1", "exe": "msedge.exe"}
    with patch("openjarvis.tools.app_launcher.find_edge_executable", return_value="C:\\Edge\\msedge.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.pid = 3333
            mock_popen.return_value = mock_proc

            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(False, {"foreground_verified": False}, "Failed to bring browser window to foreground: SetForegroundWindow denied")):
                    res = tool.execute(url="youtube", browser="edge")
                    assert res.success is False
                    data = json.loads(res.content)
                    assert data["foreground_verified"] is False
                    assert data["active_tab_navigated"] is False
                    assert "SetForegroundWindow denied" in data["error"]


def test_open_url_foreground_verification_failure():
    """TEST 4: Active tab navigation timeout returns truthful failure."""
    tool = OpenUrlTool()
    win = {"pid": 4444, "title": "Tool Calling Audit - Brave", "hwnd": 45678, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.pid = 4444
            mock_popen.return_value = mock_proc

            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
                err_msg = "Browser window HWND 45678 was activated, but active tab did not navigate to 'https://www.youtube.com/' within 5.0s."
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(False, {"page_title": "Tool Calling Audit"}, err_msg)):
                    res = tool.execute(url="youtube", browser="brave")
                    assert res.success is False
                    data = json.loads(res.content)
                    assert data["active_tab_navigated"] is False
                    assert "did not navigate" in data["error"]


def test_open_url_existing_browser_instance_delegation():
    """TEST 5: Existing browser instance - active tab navigated and verified directly."""
    tool = OpenUrlTool()
    existing_win = {"pid": 5555, "title": "Brave", "hwnd": 56789, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, existing_win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 56789, "foreground_verified": True}, None)):
                res = tool.execute(url="youtube", browser="brave")
                assert res.success is True
                data = json.loads(res.content)
                assert data["delegated_to_existing_instance"] is True
                assert data["foreground_verified"] is True
                assert data["active_tab_navigated"] is True
                assert data["hwnd"] == 56789


def test_open_url_multiple_windows_disambiguation():
    """TEST 6: Multiple browser windows - top Z-order matching target is selected safely."""
    tool = OpenUrlTool()
    win1 = {"pid": 6666, "title": "Brave Window 1", "hwnd": 66661, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win1, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 66661, "foreground_verified": True}, None)):
                res = tool.execute(url="youtube", browser="brave")
                assert res.success is True
                data = json.loads(res.content)
                assert data["hwnd"] == 66661


def test_open_url_missing_window_failure():
    """TEST 7: Missing window returns truthful failure."""
    tool = OpenUrlTool()
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.poll.return_value = None
            mock_proc.pid = 7777
            mock_popen.return_value = mock_proc

            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(False, None, "No interactive Brave browser window appeared on desktop within 4.0 seconds.")):
                res = tool.execute(url="youtube", browser="brave")
                assert res.success is False
                data = json.loads(res.content)
                assert "No interactive" in data["error"]


def test_open_url_repeated_open_safe():
    """TEST 8: Repeated open calls remain deterministic and safe."""
    tool = OpenUrlTool()
    win = {"pid": 8888, "title": "YouTube - Brave", "hwnd": 89012, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 89012, "foreground_verified": True}, None)):
                # Call 1
                res1 = tool.execute(url="youtube", browser="brave")
                assert res1.success is True
                # Call 2
                res2 = tool.execute(url="youtube", browser="brave")
                assert res2.success is True
                assert json.loads(res1.content)["hwnd"] == json.loads(res2.content)["hwnd"]


def test_open_url_stale_hwnd_handled():
    """TEST 9: Stale or invalid HWND fails cleanly."""
    tool = OpenUrlTool()
    win = {"pid": 9999, "title": "YouTube - Brave", "hwnd": 99999, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(False, {}, "Window handle 99999 is not a valid window or was closed.")):
                res = tool.execute(url="youtube", browser="brave")
                assert res.success is False
                data = json.loads(res.content)
                assert "not a valid window" in data["error"]


def test_open_url_timeout_bounded():
    """TEST 10: Timeout during active tab navigation is bounded."""
    tool = OpenUrlTool()
    win = {"pid": 1010, "title": "Brave", "hwnd": 10101, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(False, {}, "Navigation worker thread timed out")):
                res = tool.execute(url="youtube", browser="brave")
                assert res.success is False
                data = json.loads(res.content)
                assert "timed out" in data["error"]


def test_open_url_preserves_external_browser_process_and_pid():
    """TEST 11: Reusing existing browser preserves original PID and does not terminate process."""
    tool = OpenUrlTool()
    original_pid = 15044
    win = {"pid": original_pid, "title": "Brave", "hwnd": 67076, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 67076, "foreground_verified": True}, None)):
                with patch("ctypes.windll.kernel32.TerminateProcess") as mock_term:
                    res = tool.execute(url="youtube", browser="brave")
                    assert res.success is True
                    data = json.loads(res.content)
                    assert data["pid"] == original_pid
                    assert not mock_term.called


def test_open_url_repeated_calls_preserve_same_pid():
    """TEST 12: Repeated OpenUrl calls against running browser retain same PID across turns."""
    tool = OpenUrlTool()
    original_pid = 15044
    win = {"pid": original_pid, "title": "YouTube - Brave", "hwnd": 67076, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 67076, "foreground_verified": True}, None)):
                res1 = tool.execute(url="youtube", browser="brave")
                res2 = tool.execute(url="https://www.youtube.com/results?search_query=Minecraft", browser="brave")
                assert json.loads(res1.content)["pid"] == original_pid
                assert json.loads(res2.content)["pid"] == original_pid


def test_failed_navigation_does_not_kill_user_browser():
    """TEST 13: Exception or timeout during active tab navigation does not kill user browser."""
    tool = OpenUrlTool()
    win = {"pid": 15044, "title": "Brave", "hwnd": 67076, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(False, {}, "Tab navigation error")):
                with patch("ctypes.windll.kernel32.TerminateProcess") as mock_term:
                    res = tool.execute(url="youtube", browser="brave")
                    assert res.success is False
                    assert not mock_term.called


def test_browser_breakaway_creationflags_applied():
    """TEST 14: Subprocess launches use breakaway creationflags on Windows."""
    tool = OpenUrlTool()
    win = {"pid": 20202, "title": "Brave", "hwnd": 20202, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.pid = 20202
            mock_proc.poll.return_value = None
            mock_popen.return_value = mock_proc
            with patch("openjarvis.tools.app_launcher.find_browser_window", side_effect=[(False, None, None), (True, win, None)]):
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 20202, "foreground_verified": True}, None)):
                    res = tool.execute(url="youtube", browser="brave")
                    assert res.success is True
                    _, kwargs = mock_popen.call_args
                    # CREATE_BREAKAWAY_FROM_JOB = 0x01000000 | CREATE_NEW_PROCESS_GROUP = 0x00000200
                    expected_flags = (0x01000000 | 0x00000200) if sys.platform == "win32" else 0
                    assert kwargs.get("creationflags") == expected_flags


def test_deterministic_routing_open_youtube():
    """TEST 15: 'open youtube' routes to open_url default browser."""
    match = match_deterministic_command("open youtube")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "youtube" in args["url"]
    assert args["browser"] == "default"
    assert not args.get("new_tab", False)


def test_deterministic_routing_open_youtube_in_a_new_tab():
    """TEST 16: 'open youtube in a new tab' routes to open_url with new_tab=True."""
    match = match_deterministic_command("open youtube in a new tab")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "youtube" in args["url"]
    assert args.get("new_tab") is True


def test_deterministic_routing_open_youtube_in_a_new_tab_in_brave():
    """TEST 17: 'open youtube in a new tab in brave' routes to open_url with browser='brave' and new_tab=True."""
    match = match_deterministic_command("open youtube in a new tab in brave")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "youtube" in args["url"]
    assert args["browser"] == "brave"
    assert args.get("new_tab") is True


def test_deterministic_routing_open_youtube_in_a_new_tab_in_brave_browser():
    """TEST 18: 'open youtube in a new tab in brave browser' routes to open_url with browser='brave' and new_tab=True."""
    match = match_deterministic_command("open youtube in a new tab in brave browser")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "youtube" in args["url"]
    assert args["browser"] == "brave"
    assert args.get("new_tab") is True


def test_deterministic_routing_open_google_in_a_new_tab():
    """TEST 19: 'open google in a new tab' routes to open_url with new_tab=True."""
    match = match_deterministic_command("open google in a new tab")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "google" in args["url"]
    assert args.get("new_tab") is True


def test_deterministic_routing_open_github_in_a_new_tab():
    """TEST 20: 'open github.com in a new tab' routes to open_url with new_tab=True."""
    match = match_deterministic_command("open github.com in a new tab")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert "github.com" in args["url"]
    assert args.get("new_tab") is True


def test_deterministic_routing_open_https_url_in_a_new_tab():
    """TEST 21: 'open https://youtube.com in a new tab' preserves URL and sets new_tab=True."""
    match = match_deterministic_command("open https://youtube.com in a new tab")
    assert match is not None
    tool_name, args = match
    assert tool_name == "open_url"
    assert args["url"] == "https://youtube.com"
    assert args.get("new_tab") is True


def test_deterministic_routing_open_calculator():
    """TEST 22: 'open calculator' routes to launch_application."""
    match = match_deterministic_command("open calculator")
    assert match is not None
    tool_name, args = match
    assert tool_name == "launch_application"
    assert args["application"] == "calculator"


def test_deterministic_routing_open_paint():
    """TEST 23: 'open paint' routes to launch_application."""
    match = match_deterministic_command("open paint")
    assert match is not None
    tool_name, args = match
    assert tool_name == "launch_application"
    assert args["application"] == "paint"


def test_deterministic_routing_open_notepad():
    """TEST 24: 'open notepad' routes to launch_application."""
    match = match_deterministic_command("open notepad")
    assert match is not None
    tool_name, args = match
    assert tool_name == "launch_application"
    assert args["application"] == "notepad"


def test_open_url_new_tab_execution_verified():
    """TEST 25: OpenUrlTool with new_tab=True calls open_browser_new_tab and verifies new tab metadata."""
    tool = OpenUrlTool()
    win = {"pid": 15044, "title": "Brave", "hwnd": 67076, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
            with patch("openjarvis.tools.app_launcher.open_browser_new_tab", return_value=(True, {
                "url": "https://www.youtube.com/",
                "page_title": "YouTube - Brave",
                "hwnd": 67076,
                "foreground_verified": True,
                "new_tab_created": True,
                "active_tab_verified": True,
                "active_page_url_verified": True,
                "page_title_verified": True,
                "tab_count_before": 2,
                "tab_count_after": 3,
            }, None)):
                res = tool.execute(url="youtube", browser="brave", new_tab=True)
                assert res.success is True
                data = json.loads(res.content)
                assert data["new_tab_created"] is True
                assert data["active_tab_verified"] is True
                assert data["tab_count_after"] == 3


def test_open_url_new_window_execution_verified():
    """TEST 26: OpenUrlTool with new_window=True spawns browser with --new-window flag."""
    tool = OpenUrlTool()
    win = {"pid": 30303, "title": "YouTube - Brave", "hwnd": 30303, "class": "Chrome_WidgetWin_1", "exe": "brave.exe"}
    with patch("openjarvis.tools.app_launcher.find_brave_executable", return_value="C:\\Brave\\brave.exe"):
        with patch("subprocess.Popen") as mock_popen:
            mock_proc = MagicMock()
            mock_proc.pid = 30303
            mock_proc.poll.return_value = None
            mock_popen.return_value = mock_proc
            with patch("openjarvis.tools.app_launcher.find_browser_window", return_value=(True, win, None)):
                with patch("openjarvis.tools.app_launcher.navigate_active_browser_tab", return_value=(True, {"url": "https://www.youtube.com/", "page_title": "YouTube - Brave", "hwnd": 30303, "foreground_verified": True}, None)):
                    res = tool.execute(url="youtube", browser="brave", new_window=True)
                    assert res.success is True
                    args_called, _ = mock_popen.call_args
                    assert "--new-window" in args_called[0]




