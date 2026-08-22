"""Unit tests for LaunchApplicationTool, OpenUrlTool, and DesktopActivationManager."""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest
from openjarvis.learning.routing.command_router import match_deterministic_command
from openjarvis.tools.app_launcher import (
    DesktopActivationManager,
    LaunchApplicationTool,
    OpenUrlTool,
    find_brave_executable,
    sanitize_url,
)


def test_sanitize_url():
    assert sanitize_url("https://www.youtube.com/") == "https://www.youtube.com/"
    assert sanitize_url("youtube") == "https://www.youtube.com/"
    assert sanitize_url("youtube.com") == "https://www.youtube.com/"
    assert sanitize_url("google") == "https://www.google.com/"
    assert sanitize_url("github") == "https://www.github.com/"
    assert sanitize_url("https://example.com/test?q=1") == "https://example.com/test?q=1"
    assert sanitize_url("example.com") == "https://example.com"
    # Invalid schemes or empty
    assert sanitize_url("") is None
    assert sanitize_url("javascript:alert(1)") is None
    assert sanitize_url("file:///etc/passwd") is None


def test_launch_application_tool_validation():
    tool = LaunchApplicationTool()

    # Empty
    res_empty = tool.execute(application="")
    assert not res_empty.success
    assert "empty" in json.loads(res_empty.content)["error"]

    # Not in allowlist
    res_bad = tool.execute(application="powershell_malicious_command")
    assert not res_bad.success
    assert "allowlist" in json.loads(res_bad.content)["error"]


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
    mock_popen.assert_called_once()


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
    # Should invoke explorer.exe with AppsFolder
    mock_popen.assert_called_once()
    args, kwargs = mock_popen.call_args
    assert "explorer.exe" in args[0][0]
    assert "Microsoft.Paint" in args[0][1]


def test_open_url_tool_invalid_url():
    tool = OpenUrlTool()
    res = tool.execute(url="invalid_scheme://test")
    assert not res.success
    assert "Invalid URL" in json.loads(res.content)["error"]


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
    assert not data["delegated_to_existing_instance"]


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_delegated(mock_popen, mock_find_brave, mock_verify):
    mock_find_brave.return_value = r"C:\Brave\brave.exe"
    mock_proc = MagicMock()
    mock_proc.pid = 8888
    mock_proc.poll.return_value = 21
    mock_popen.return_value = mock_proc
    mock_verify.return_value = (True, {"pid": 15044, "window_title": "YouTube - Brave"})

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert res.success
    data = json.loads(res.content)
    assert data["browser"] == "Brave"
    assert data["delegated_to_existing_instance"] is True


@patch("openjarvis.tools.app_launcher.verify_interactive_window")
@patch("openjarvis.tools.app_launcher.find_brave_executable")
@patch("subprocess.Popen")
def test_open_url_brave_window_not_found(mock_popen, mock_find_brave, mock_verify):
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


@patch("openjarvis.tools.app_launcher.find_brave_executable")
def test_open_url_brave_not_found(mock_find_brave):
    mock_find_brave.return_value = None

    tool = OpenUrlTool()
    res = tool.execute(url="https://www.youtube.com/", browser="brave")

    assert not res.success
    data = json.loads(res.content)
    assert "not installed" in data["error"]


def test_match_deterministic_command():
    # Applications
    assert match_deterministic_command("open paint") == ("launch_application", {"application": "paint"})
    assert match_deterministic_command("launch file explorer") == ("launch_application", {"application": "explorer"})
    assert match_deterministic_command("run calculator") == ("launch_application", {"application": "calc"})
    assert match_deterministic_command("open notepad") == ("launch_application", {"application": "notepad"})
    assert match_deterministic_command("start task manager") == ("launch_application", {"application": "taskmgr"})
    assert match_deterministic_command("open cmd") == ("launch_application", {"application": "cmd"})
    assert match_deterministic_command("open powershell") == ("launch_application", {"application": "powershell"})

    # Specific browsers
    assert match_deterministic_command("open youtube in brave") == ("open_url", {"url": "youtube", "browser": "brave"})
    assert match_deterministic_command("open youtube in chrome") == ("open_url", {"url": "youtube", "browser": "chrome"})
    assert match_deterministic_command("open youtube in edge") == ("open_url", {"url": "youtube", "browser": "edge"})
    assert match_deterministic_command("open youtube in default browser") == ("open_url", {"url": "youtube", "browser": "default"})

    # Duplicate target normalization
    assert match_deterministic_command("open youtube in youtube") == ("open_url", {"url": "youtube", "browser": "default"})
    assert match_deterministic_command("open google in google") == ("open_url", {"url": "google", "browser": "default"})

    # Default URLs
    assert match_deterministic_command("open youtube") == ("open_url", {"url": "youtube", "browser": "default"})
    assert match_deterministic_command("open https://www.google.com") == ("open_url", {"url": "https://www.google.com", "browser": "default"})

    # Standalone browser opens
    assert match_deterministic_command("open brave") == ("open_url", {"url": "https://www.google.com/", "browser": "brave"})
    assert match_deterministic_command("open chrome") == ("open_url", {"url": "https://www.google.com/", "browser": "chrome"})
    assert match_deterministic_command("open edge") == ("open_url", {"url": "https://www.bing.com/", "browser": "edge"})

    # Normal conversation / not deterministic
    assert match_deterministic_command("what is 2 + 2") is None
    assert match_deterministic_command("help me write a python script") is None
    assert match_deterministic_command("hello how are you?") is None
    assert match_deterministic_command("explain quantum mechanics") is None
    assert match_deterministic_command("what is the weather today?") is None
