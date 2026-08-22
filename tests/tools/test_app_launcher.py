"""Unit and regression tests for LaunchApplicationTool, OpenUrlTool, and DesktopActivationManager."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from openjarvis.learning.routing.command_router import match_deterministic_command
from openjarvis.tools.app_launcher import (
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


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_success(mock_popen, mock_find_brave, mock_verify):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 8888
    mock_proc.poll.return_value = None
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 8888, "window_title": "YouTube - Brave"})

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert res.success
    data = json.loads(res.content)
    assert data["browser"] == "Brave"
    assert data["url"] == "https://www.youtube.com/"
    assert data["pid"] == 8888


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_delegation_success(mock_popen, mock_find_brave, mock_verify):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 9999
    mock_proc.poll.return_value = 0  # Exited immediately (delegated to running instance)
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 7777, "window_title": "YouTube - Brave"})

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert res.success
    data = json.loads(res.content)
    assert data["browser"] == "Brave"
    assert data["delegated_to_existing_instance"] is True
    assert data["pid"] == 7777


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_timeout_failure(mock_popen, mock_find_brave, mock_verify):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 8888
    mock_proc.poll.return_value = None
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (False, None)

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert not res.success
    data = json.loads(res.content)
    assert "no visible Brave window appeared" in data["error"]


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
def test_open_url_default_browser_truthfulness(mock_verify):
    tool = OpenUrlTool()

    # Success case
    mock_verify.return_value = (True, {"pid": 1111, "window_title": "Default Browser"})
    res_ok = tool.execute(url="https://www.google.com/", browser="default")
    assert res_ok.success
    assert json.loads(res_ok.content)["success"] is True

    # Failure / unverified case must NEVER return success=True
    mock_verify.return_value = (False, None)
    res_fail = tool.execute(url="https://www.google.com/", browser="default")
    assert not res_fail.success
    assert json.loads(res_fail.content)["success"] is False
    assert "no visible browser window appeared" in json.loads(res_fail.content)["error"]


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
    assert match_deterministic_command("open youtube in brave") == ("open_url", {"url": "youtube", "browser": "brave"})
    assert match_deterministic_command("open youtube in youtube") == ("open_url", {"url": "youtube", "browser": "default"})
    assert match_deterministic_command("open youtube") == ("open_url", {"url": "youtube", "browser": "default"})
    # Compound instructions must not be hijacked as single app launches
    assert match_deterministic_command("open calculator and calculate 5 multiplied by 6") is None
    assert match_deterministic_command("calculate 5 multiplied by 6") is None
    assert match_deterministic_command("what is 5 * 6") is None

