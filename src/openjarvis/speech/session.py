"""VoiceSession — unified voice interaction loop for OpenJarvis.

Connects:
MICROPHONE / AUDIO BYTES
    ↓
SPEECH-TO-TEXT (faster-whisper / openai / deepgram)
    ↓
NORMAL ORCHESTRATOR REQUEST (model="auto")
    ↓
TOOL EXECUTION (Browser / Shell / Storage / etc.)
    ↓
CANONICAL FINAL TEXT RESPONSE
    ↓
TEXT-TO-SPEECH (system / cartesia / openai_tts / kokoro)
    ↓
AUDIO PLAYBACK THROUGH SPEAKERS
"""

from __future__ import annotations

import io
import logging
import os
import platform
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Tuple

from openjarvis.core.config import JarvisConfig, load_config
from openjarvis.core.events import EventBus
from openjarvis.core.types import Message, Role, ToolResult
from openjarvis.speech._discovery import get_speech_backend, get_tts_backend
from openjarvis.speech.tts import TTSResult

logger = logging.getLogger(__name__)


@dataclass
class VoiceTurnResult:
    """Result of a single voice interaction turn."""

    user_text: str = ""
    response_text: str = ""
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    audio_data: bytes = b""
    audio_format: str = ""
    duration_seconds: float = 0.0
    stt_duration_seconds: float = 0.0
    llm_duration_seconds: float = 0.0
    tts_duration_seconds: float = 0.0
    success: bool = True
    error: Optional[str] = None
    played: bool = False


class VoiceSession:
    """Thread-safe, re-entrant voice interaction session managing the end-to-end loop."""

    def __init__(
        self,
        config: Optional[JarvisConfig] = None,
        *,
        engine: Any = None,
        model_name: str = "",
        agent: Any = None,
        stt_backend: Any = None,
        tts_backend: Any = None,
        bus: Optional[EventBus] = None,
    ) -> None:
        self.config = config or load_config()
        self.bus = bus or EventBus(record_history=False)
        self._lock = threading.Lock()
        self._is_running = False
        self._cancelled = False
        self._system = platform.system().lower()

        # Resolve STT & TTS
        self.stt_backend = stt_backend or get_speech_backend(self.config)
        self.tts_backend = tts_backend or get_tts_backend(self.config)

        # Resolve Engine & Agent if not supplied
        if engine is None or agent is None:
            from openjarvis.engine import get_engine
            from openjarvis.intelligence import register_builtin_models

            register_builtin_models()
            resolved = get_engine(self.config)
            if resolved:
                eng_name, eng = resolved
                self.engine = engine or eng
                self.model_name = model_name or self.config.intelligence.default_model
            else:
                self.engine = None
                self.model_name = ""

            if agent is None:
                from openjarvis.agents.orchestrator import OrchestratorAgent
                from openjarvis.core.registry import ToolRegistry

                # Load all available tools
                import openjarvis.tools  # noqa: F401
                tools_list = []
                for k in ToolRegistry.keys():
                    if ToolRegistry.contains(k):
                        try:
                            t_entry = ToolRegistry.get(k)
                            t_inst = t_entry() if callable(t_entry) else t_entry
                            tools_list.append(t_inst)
                        except Exception:
                            pass
                self.agent = OrchestratorAgent(
                    engine=self.engine,
                    model=self.model_name or "auto",
                    tools=tools_list,
                    bus=self.bus,
                )
            else:
                self.agent = agent
        else:
            self.engine = engine
            self.model_name = model_name or getattr(engine, "model", "auto")
            self.agent = agent

        # Keep multi-turn conversation messages in memory
        self.messages: List[Message] = []

    def cancel(self) -> None:
        """Signal cancellation of any currently in-flight voice turn."""
        self._cancelled = True

    def reset(self) -> None:
        """Reset conversation context and internal states."""
        with self._lock:
            self.messages.clear()
            self._cancelled = False
            self._is_running = False

    def process_audio(
        self,
        audio_bytes: bytes,
        *,
        format: str = "wav",
        language: Optional[str] = None,
        auto_speak: bool = True,
    ) -> VoiceTurnResult:
        """Execute a full turn: STT -> Orchestrator -> Text -> TTS -> Speakers."""
        if not audio_bytes or len(audio_bytes) < 100:
            return VoiceTurnResult(
                success=False,
                error="Empty or invalid audio input received",
            )

        if not self.stt_backend:
            return VoiceTurnResult(
                success=False,
                error="No speech-to-text backend configured or available",
            )

        if self._cancelled:
            return VoiceTurnResult(
                success=False,
                error="Turn cancelled by user",
            )

        t0 = time.time()

        # 1. STT Phase
        try:
            stt_res = self.stt_backend.transcribe(audio_bytes, format=format, language=language)
            user_text = (stt_res.text or "").strip()
        except Exception as exc:
            logger.exception("STT Transcription failed")
            return VoiceTurnResult(
                success=False,
                error=f"Speech transcription failed: {exc}",
            )

        stt_duration = time.time() - t0

        if not user_text:
            return VoiceTurnResult(
                success=False,
                error="No speech detected in audio input",
                stt_duration_seconds=stt_duration,
            )

        if self._cancelled:
            return VoiceTurnResult(
                user_text=user_text,
                success=False,
                error="Turn cancelled by user",
                stt_duration_seconds=stt_duration,
            )

        # 2. Forward to text processor
        turn = self.process_text(user_text, auto_speak=auto_speak)
        turn.stt_duration_seconds = stt_duration
        return turn

    def process_text(
        self,
        user_text: str,
        *,
        auto_speak: bool = True,
    ) -> VoiceTurnResult:
        """Execute text turn: Orchestrator -> Response -> TTS -> Speakers."""
        clean_text = user_text.strip()
        if not clean_text:
            return VoiceTurnResult(success=False, error="Empty input text")

        if self._cancelled:
            return VoiceTurnResult(
                user_text=clean_text,
                success=False,
                error="Turn cancelled by user",
            )

        with self._lock:
            if self._is_running:
                return VoiceTurnResult(
                    user_text=clean_text,
                    success=False,
                    error="Session is already busy processing a request",
                )
            self._is_running = True

        t_llm_start = time.time()

        try:
            # Append user message
            user_msg = Message(role=Role.USER, content=clean_text)
            self.messages.append(user_msg)

            # 2. Agent / Orchestrator Execution
            response_text = ""
            tool_calls_record: List[Dict[str, Any]] = []

            if hasattr(self.agent, "run"):
                from openjarvis.agents._stubs import AgentContext

                agent_ctx = AgentContext()
                for msg in self.messages[:-1]:
                    if getattr(msg, "role", None) != Role.SYSTEM:
                        agent_ctx.conversation.add(msg)
                try:
                    res = self.agent.run(clean_text, context=agent_ctx)
                except TypeError:
                    res = self.agent.run(clean_text)

                if isinstance(res, str):
                    response_text = res
                elif hasattr(res, "content"):
                    response_text = res.content
                elif isinstance(res, dict):
                    response_text = res.get("content", "") or res.get("response", "")
            elif self.engine:
                engine_res = self.engine.generate(self.messages, model=self.model_name or "auto")
                response_text = engine_res.get("content", "")

            llm_duration = time.time() - t_llm_start

            # Store assistant message
            self.messages.append(Message(role=Role.ASSISTANT, content=response_text))

            if self._cancelled:
                return VoiceTurnResult(
                    user_text=clean_text,
                    response_text=response_text,
                    llm_duration_seconds=llm_duration,
                    success=False,
                    error="Turn cancelled before TTS synthesis",
                )

            # 3. TTS Synthesis Phase
            t_tts_start = time.time()
            audio_bytes = b""
            audio_fmt = ""
            duration_sec = 0.0

            if auto_speak and response_text and self.tts_backend:
                try:
                    tts_res: TTSResult = self.tts_backend.synthesize(response_text)
                    audio_bytes = tts_res.audio
                    audio_fmt = tts_res.format or "wav"
                    duration_sec = tts_res.duration_seconds
                except Exception as exc:
                    logger.warning("TTS generation failed (text response preserved): %s", exc)

            tts_duration = time.time() - t_tts_start

            # 4. Audio Playback Phase
            played = False
            if auto_speak and audio_bytes and not self._cancelled:
                try:
                    played = self.play_audio(audio_bytes, format=audio_fmt)
                except Exception as exc:
                    logger.warning("Audio playback failed: %s", exc)

            return VoiceTurnResult(
                user_text=clean_text,
                response_text=response_text,
                tool_calls=tool_calls_record,
                audio_data=audio_bytes,
                audio_format=audio_fmt,
                duration_seconds=duration_sec,
                llm_duration_seconds=llm_duration,
                tts_duration_seconds=tts_duration,
                success=True,
                played=played,
            )
        finally:
            with self._lock:
                self._is_running = False

    def play_audio(self, audio_bytes: bytes, format: str = "wav") -> bool:
        """Play audio bytes to speaker using local OS audio system."""
        if not audio_bytes or self._cancelled:
            return False

        if self._system == "windows":
            try:
                import winsound

                if format.lower() == "wav":
                    winsound.PlaySound(audio_bytes, winsound.SND_MEMORY)
                    return True
            except Exception as exc:
                logger.debug("winsound playback failed: %s", exc)

        # Fallback via temporary file and system player
        suffix = f".{format.lower()}" if format else ".wav"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tf:
            temp_path = tf.name
            tf.write(audio_bytes)

        try:
            if self._system == "windows":
                # PowerShell Media.SoundPlayer for WAV files
                cmd = [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    f"(New-Object Media.SoundPlayer '{temp_path}').PlaySync()",
                ]
                res = subprocess.run(cmd, capture_output=True, timeout=30)
                return res.returncode == 0
            elif self._system == "darwin":
                res = subprocess.run(["afplay", temp_path], capture_output=True, timeout=30)
                return res.returncode == 0
            else:
                for player in ("aplay", "paplay", "ffplay", "mpv"):
                    if shutil.which(player):
                        res = subprocess.run([player, temp_path], capture_output=True, timeout=30)
                        return res.returncode == 0
                return False
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except OSError:
                    pass


__all__ = ["VoiceSession", "VoiceTurnResult"]
