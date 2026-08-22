"""Tests for VoiceSession interaction loop."""

from unittest.mock import MagicMock, patch

import pytest

from openjarvis.core.types import Message, Role
from openjarvis.speech._stubs import TranscriptionResult
from openjarvis.speech.session import VoiceSession, VoiceTurnResult
from openjarvis.speech.tts import TTSResult


@pytest.fixture
def mock_stt():
    stt = MagicMock()
    stt.backend_id = "mock_stt"
    stt.transcribe.return_value = TranscriptionResult(
        text="What is the capital of France?",
        language="en",
        confidence=0.98,
        duration_seconds=1.5,
        segments=[],
    )
    return stt


@pytest.fixture
def mock_tts():
    tts = MagicMock()
    tts.backend_id = "mock_tts"
    tts.health.return_value = True
    tts.synthesize.return_value = TTSResult(
        audio=b"RIFFmockwavbytes",
        format="wav",
        duration_seconds=1.2,
        voice_id="default",
    )
    return tts


@pytest.fixture
def mock_agent():
    agent = MagicMock()
    agent.run.return_value = "The capital of France is Paris."
    return agent


def test_voice_session_process_audio_full_loop(mock_stt, mock_tts, mock_agent):
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )

    with patch.object(session, "play_audio", return_value=True) as mock_play:
        result: VoiceTurnResult = session.process_audio(b"12345" * 30, format="wav", auto_speak=True)

    assert result.success is True
    assert result.user_text == "What is the capital of France?"
    assert result.response_text == "The capital of France is Paris."
    assert result.audio_data == b"RIFFmockwavbytes"
    assert result.audio_format == "wav"
    assert result.played is True
    mock_stt.transcribe.assert_called_once()
    mock_agent.run.assert_called_once()
    mock_tts.synthesize.assert_called_once_with("The capital of France is Paris.")
    mock_play.assert_called_once()


def test_voice_session_multi_turn_context(mock_stt, mock_tts, mock_agent):
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )

    with patch.object(session, "play_audio", return_value=True):
        r1 = session.process_text("First request", auto_speak=False)
        assert r1.success is True
        assert len(session.messages) == 2  # user + assistant

        r2 = session.process_text("Second request", auto_speak=False)
        assert r2.success is True
        assert len(session.messages) == 4  # 2 users + 2 assistants


def test_voice_session_empty_audio(mock_stt, mock_tts, mock_agent):
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )

    res = session.process_audio(b"", format="wav")
    assert res.success is False
    assert "Empty or invalid" in res.error


def test_voice_session_silence_no_speech(mock_stt, mock_tts, mock_agent):
    mock_stt.transcribe.return_value = TranscriptionResult(text="", language="en")
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )

    res = session.process_audio(b"12345" * 30, format="wav")
    assert res.success is False
    assert "No speech detected" in res.error


def test_voice_session_tts_failure_preserves_text(mock_stt, mock_tts, mock_agent):
    mock_tts.synthesize.side_effect = RuntimeError("TTS Service down")
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )

    result = session.process_text("Hello", auto_speak=True)
    assert result.success is True
    assert result.response_text == "The capital of France is Paris."
    assert result.audio_data == b""
    assert result.played is False


def test_voice_session_cancellation(mock_stt, mock_tts, mock_agent):
    session = VoiceSession(
        stt_backend=mock_stt,
        tts_backend=mock_tts,
        agent=mock_agent,
    )
    session.cancel()
    res = session.process_audio(b"12345" * 30, format="wav")
    assert res.success is False
    assert "cancelled" in res.error.lower()
