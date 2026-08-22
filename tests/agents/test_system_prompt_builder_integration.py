from __future__ import annotations

from pathlib import Path

from openjarvis.core.config import MemoryFilesConfig, SystemPromptConfig


def test_base_agent_uses_builder(tmp_path: Path):
    soul = tmp_path / "SOUL.md"
    soul.write_text("I am Jarvis.")
    memory = tmp_path / "MEMORY.md"
    memory.write_text("- User likes Python")

    from openjarvis.prompt.builder import SystemPromptBuilder

    builder = SystemPromptBuilder(
        agent_template="You are a helpful assistant.",
        memory_files_config=MemoryFilesConfig(
            soul_path=str(soul),
            memory_path=str(memory),
            user_path=str(tmp_path / "USER.md"),
        ),
        system_prompt_config=SystemPromptConfig(),
    )
    prompt = builder.build()
    assert "Jarvis" in prompt
    assert "Python" in prompt
    assert "helpful assistant" in prompt
    assert "MANDATORY EXECUTION & GROUNDING INVARIANTS" in prompt


def test_custom_minimal_prompt_preserves_mandatory_grounding():
    from openjarvis.prompt.builder import SystemPromptBuilder

    builder = SystemPromptBuilder(
        agent_template="You are OpenJarvis, a helpful AI assistant.",
    )
    prompt = builder.build()
    assert "You are OpenJarvis, a helpful AI assistant." in prompt
    assert "MANDATORY EXECUTION & GROUNDING INVARIANTS" in prompt
    assert "You must execute ONLY the actions explicitly requested by the user" in prompt


def test_base_agent_build_messages_preserves_mandatory_grounding():
    from unittest.mock import MagicMock
    from openjarvis.agents._stubs import BaseAgent
    from openjarvis.prompt.builder import SystemPromptBuilder

    class DummyAgent(BaseAgent):
        def run(self, input, context=None, **kwargs):
            pass

    mock_engine = MagicMock()
    builder = SystemPromptBuilder(agent_template="You are OpenJarvis, a helpful AI assistant.")
    agent = DummyAgent(mock_engine, "test-model", prompt_builder=builder)
    messages = agent._build_messages(
        "open youtube and search for minecraft",
    )
    assert len(messages) == 2
    system_msg = messages[0].content
    assert "You are OpenJarvis, a helpful AI assistant." in system_msg
    assert "MANDATORY EXECUTION & GROUNDING INVARIANTS" in system_msg
    assert "You must execute ONLY the actions explicitly requested by the user" in system_msg

