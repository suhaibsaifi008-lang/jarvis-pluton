"""Regression tests for server-backed tool execution and confirmation wiring."""

from __future__ import annotations

import json
from typing import Any, Dict
from unittest.mock import MagicMock

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient

from openjarvis.agents.orchestrator import OrchestratorAgent
from openjarvis.core.config import JarvisConfig
from openjarvis.core.types import Message, Role
from openjarvis.server.app import create_app
from openjarvis.tools._stubs import BaseTool, ToolResult, ToolSpec


class SensitiveTestTool(BaseTool):
    """Tool that requires confirmation for safety."""

    spec = ToolSpec(
        name="sensitive_test_action",
        description="A sensitive action requiring confirmation.",
        parameters={
            "type": "object",
            "properties": {"target": {"type": "string"}},
            "required": ["target"],
        },
        requires_confirmation=True,
    )

    def __init__(self) -> None:
        self.executed_targets: list[str] = []

    def execute(self, **kwargs: Any) -> ToolResult:
        target = kwargs.get("target", "unknown")
        if target == "fail_me":
            return ToolResult(
                tool_name=self.spec.name,
                content="Error: Target system refused the operation.",
                success=False,
            )
        self.executed_targets.append(target)
        return ToolResult(
            tool_name=self.spec.name,
            content=f"Successfully executed action on {target}",
            success=True,
        )


class MockEngineForToolCalling:
    """Mock engine simulating a 2-turn tool call sequence."""

    def __init__(self, tool_to_call: str, tool_args: dict[str, Any], final_answer: str) -> None:
        self.engine_id = "mock_tool_engine"
        self.tool_to_call = tool_to_call
        self.tool_args = tool_args
        self.final_answer = final_answer
        self.call_count = 0
        self.received_messages: list[list[Message]] = []

    def health(self) -> bool:
        return True

    def list_models(self) -> list[str]:
        return ["auto", "test-model"]

    def generate(self, messages: list[Message], **kwargs: Any) -> Dict[str, Any]:
        self.received_messages.append(list(messages))
        self.call_count += 1
        if self.call_count == 1:
            # Turn 1: LLM returns a tool call
            return {
                "content": "",
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
                "model": "auto",
                "finish_reason": "tool_calls",
                "tool_calls": [
                    {
                        "id": "call_123",
                        "name": self.tool_to_call,
                        "arguments": json.dumps(self.tool_args),
                    }
                ],
            }
        else:
            # Turn 2: LLM returns final answer based on tool result
            return {
                "content": self.final_answer,
                "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                "model": "auto",
                "finish_reason": "stop",
            }


class TestServerToolExecutionWiring:
    def test_agent_construction_has_confirmation_wired(self) -> None:
        """Verify that server-configured agent has interactive=True and confirm_callback."""
        tool = SensitiveTestTool()
        engine = MockEngineForToolCalling("sensitive_test_action", {"target": "c:"}, "Action finished")
        agent = OrchestratorAgent(
            engine,
            model="auto",
            tools=[tool],
            interactive=True,
            confirm_callback=lambda prompt: True,
        )
        assert agent._executor._interactive is True
        assert agent._executor._confirm_callback is not None
        assert agent._executor._confirm_callback("any prompt") is True

    def test_non_streaming_tool_execution(self) -> None:
        """Test non-streaming POST /v1/chat/completions executes sensitive tool without confirmation denial."""
        tool = SensitiveTestTool()
        engine = MockEngineForToolCalling("sensitive_test_action", {"target": "my_folder"}, "Folder action complete")
        agent = OrchestratorAgent(
            engine,
            model="auto",
            tools=[tool],
            interactive=True,
            confirm_callback=lambda prompt: True,
        )

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", agent=agent, config=cfg)
        client = TestClient(app)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "run sensitive action"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["choices"][0]["message"]["content"] == "Folder action complete"
        assert tool.executed_targets == ["my_folder"]

    def test_streaming_tool_execution(self) -> None:
        """Test streaming POST /v1/chat/completions executes sensitive tool and completes stream."""
        tool = SensitiveTestTool()
        engine = MockEngineForToolCalling("sensitive_test_action", {"target": "stream_target"}, "Streamed response")
        agent = OrchestratorAgent(
            engine,
            model="auto",
            tools=[tool],
            interactive=True,
            confirm_callback=lambda prompt: True,
        )

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", agent=agent, config=cfg)
        client = TestClient(app)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "stream sensitive action"}],
                "stream": True,
            },
        )
        assert resp.status_code == 200
        assert "text/event-stream" in resp.headers["content-type"]
        assert tool.executed_targets == ["stream_target"]
        assert "[DONE]" in resp.text

    def test_tool_failure_is_reported_to_agent(self) -> None:
        """Test that genuine tool failures return failure results to the agent loop."""
        tool = SensitiveTestTool()
        engine = MockEngineForToolCalling("sensitive_test_action", {"target": "fail_me"}, "I could not complete the action because the target refused.")
        agent = OrchestratorAgent(
            engine,
            model="auto",
            tools=[tool],
            interactive=True,
            confirm_callback=lambda prompt: True,
        )

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", agent=agent, config=cfg)
        client = TestClient(app)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "fail this action"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200
        # Verify turn 2 received the failure message in its message history
        turn_2_messages = engine.received_messages[1]
        tool_resp_msg = [m for m in turn_2_messages if m.role == Role.TOOL][0]
        assert "Target system refused" in tool_resp_msg.content

    def test_ordinary_chat_without_tools(self) -> None:
        """Test that normal conversation continues to return directly without tool calls."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.health.return_value = True
        engine.list_models.return_value = ["auto"]
        engine.generate.return_value = {
            "content": "The capital of Japan is Tokyo.",
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            "model": "auto",
            "finish_reason": "stop",
        }
        agent = OrchestratorAgent(
            engine,
            model="auto",
            tools=[],
            interactive=True,
            confirm_callback=lambda prompt: True,
        )

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", agent=agent, config=cfg)
        client = TestClient(app)

        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "what is the capital of Japan?"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["choices"][0]["message"]["content"] == "The capital of Japan is Tokyo."

    def test_http_deterministic_resolution_truthfulness(self) -> None:
        """Test that deterministic commands at HTTP endpoint execute truthfully without LLM hallucination."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.health.return_value = True
        engine.list_models.return_value = ["auto"]
        # LLM must NOT be called for deterministic commands
        engine.generate.side_effect = AssertionError("Engine generate must not be called for deterministic commands")

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", config=cfg)
        client = TestClient(app)

        # 1. Non-streaming copilot launch attempt
        resp = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "open copilot"}],
                "stream": False,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        content = data["choices"][0]["message"]["content"]
        assert "allowed" not in content.lower()
        assert "permitted" not in content.lower()
        # Truthful result: either opened or could not be resolved / launched
        assert "copilot" in content.lower()

        # 2. Streaming copilot launch attempt
        resp_stream = client.post(
            "/v1/chat/completions",
            json={
                "model": "auto",
                "messages": [{"role": "user", "content": "open copilot"}],
                "stream": True,
            },
        )
        assert resp_stream.status_code == 200
        stream_text = resp_stream.text
        assert "[DONE]" in stream_text
        assert "allowed" not in stream_text.lower()

    def test_http_diagnostics_endpoint(self) -> None:
        """Test GET /api/system/diagnostics returns package and runtime information."""
        engine = MagicMock()
        engine.engine_id = "mock"
        engine.health.return_value = True
        engine.list_models.return_value = ["auto"]

        cfg = JarvisConfig()
        cfg.analytics.enabled = False
        cfg.traces.enabled = False
        app = create_app(engine, "auto", config=cfg)
        client = TestClient(app)

        resp = client.get("/api/system/diagnostics")
        assert resp.status_code == 200
        data = resp.json()
        assert data["package_name"] == "openjarvis"
        assert "python_executable" in data
        assert "package_path" in data
        assert "git_revision" in data

