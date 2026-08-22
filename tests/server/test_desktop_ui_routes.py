"""Test HTTP runtime integration with desktop UI automation tools."""

import json
from unittest.mock import MagicMock, patch
from fastapi.testclient import TestClient
from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.types import Message, Role, ToolCall, ToolResult
from openjarvis.engine._stubs import InferenceEngine
from openjarvis.server.app import create_app
from openjarvis.tools.desktop_ui import (
    DesktopClickTool,
    DesktopInspectTool,
    DesktopPressTool,
    DesktopTypeTool,
)


class MockInferenceEngine(InferenceEngine):
    def __init__(self, responses=None):
        self.responses = responses or []
        self.call_count = 0

    def generate(self, messages, **kwargs):
        if self.call_count < len(self.responses):
            resp = self.responses[self.call_count]
            self.call_count += 1
            return resp
        return {"content": "Task completed."}

    def generate_stream(self, messages, **kwargs):
        resp = self.generate(messages, **kwargs)
        yield resp.get("content", "")

    def stream(self, messages, **kwargs):
        yield from self.generate_stream(messages, **kwargs)

    def list_models(self):
        return ["mock-model"]

    def health(self):
        return True


def test_http_chat_completions_desktop_tool_calling():
    """Test full conversational turn invoking desktop_click via HTTP /v1/chat/completions."""
    # Step 1: Model decides to call desktop_click on Calculator
    step1_response = {
        "content": "I will click the equals button on Calculator.",
        "tool_calls": [
            {
                "id": "call_1",
                "name": "desktop_click",
                "arguments": json.dumps({"window_title": "Calculator", "automation_id": "equalButton"}),
            }
        ],
    }
    # Step 2: Model receives ToolResult and gives final answer
    step2_response = {
        "content": "I clicked the Equals button on Calculator.",
        "tool_calls": [],
    }

    engine = MockInferenceEngine([step1_response, step2_response])
    tools = [DesktopInspectTool(), DesktopClickTool(), DesktopTypeTool(), DesktopPressTool()]
    agent = OrchestratorAgent(engine=engine, model="mock-model", tools=tools, max_turns=3)

    app = create_app(engine=engine, model="mock-model", agent=agent)
    client = TestClient(app)

    with patch("openjarvis.tools.desktop_ui._run_in_desktop_thread") as mock_run:
        mock_run.return_value = {
            "success": True,
            "action": "click",
            "window_title": "Calculator",
            "target": {"automation_id": "equalButton", "name": "Equals"},
        }

        # Test stream=False
        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "mock-model",
                "messages": [{"role": "user", "content": "Click the equals button on Calculator"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200, f"HTTP request failed: {resp.text}"
        data = resp.json()
        assert "I clicked the Equals button" in data["choices"][0]["message"]["content"]


def test_http_chat_completions_stream_mode():
    """Test stream=True streaming through /v1/chat/completions."""
    engine = MockInferenceEngine([{"content": "Calculator operation finished."}])
    tools = [DesktopInspectTool(), DesktopClickTool()]
    agent = OrchestratorAgent(engine=engine, model="mock-model", tools=tools, max_turns=2)

    app = create_app(engine=engine, model="mock-model", agent=agent)
    client = TestClient(app)

    resp = client.post(
        "/v1/chat/completions",
        json={
            "model": "mock-model",
            "messages": [{"role": "user", "content": "Hello"}],
            "stream": True,
        },
    )
    assert resp.status_code == 200
    lines = [line for line in resp.text.split("\n") if line.startswith("data: ")]
    assert len(lines) > 0
    assert "[DONE]" in lines[-1]
