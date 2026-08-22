"""System / OS native text-to-speech backend.

Supports native text-to-speech without external API keys:
- Windows: System.Speech.Synthesis
- macOS: say
- Linux: espeak / spd-say
"""

from __future__ import annotations

import io
import logging
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import List

from openjarvis.core.registry import TTSRegistry
from openjarvis.speech.tts import TTSBackend, TTSResult

logger = logging.getLogger(__name__)


@TTSRegistry.register("system")
class SystemTTSBackend(TTSBackend):
    """Local OS-native TTS backend requiring no external network or API keys."""

    backend_id = "system"

    def __init__(self, *, voice_id: str = "") -> None:
        self._voice_id = voice_id
        self._system = platform.system().lower()

    def health(self) -> bool:
        """Check if OS-native TTS capability is available."""
        if self._system == "windows":
            return shutil.which("powershell.exe") is not None or shutil.which("powershell") is not None
        elif self._system == "darwin":
            return shutil.which("say") is not None
        else:
            return shutil.which("espeak") is not None or shutil.which("spd-say") is not None

    def available_voices(self) -> List[str]:
        """Return available voice identifiers."""
        if self._voice_id:
            return [self._voice_id]
        return ["default"]

    def synthesize(
        self,
        text: str,
        *,
        voice_id: str = "",
        speed: float = 1.0,
        output_format: str = "wav",
    ) -> TTSResult:
        """Synthesize text into audio bytes using native OS speech synthesizer."""
        clean_text = text.strip()
        if not clean_text:
            return TTSResult(audio=b"", format=output_format, voice_id=voice_id or self._voice_id)

        target_voice = voice_id or self._voice_id

        if self._system == "windows":
            return self._synthesize_windows(clean_text, target_voice, speed, output_format)
        elif self._system == "darwin":
            return self._synthesize_darwin(clean_text, target_voice, speed, output_format)
        else:
            return self._synthesize_linux(clean_text, target_voice, speed, output_format)

    def _synthesize_windows(
        self,
        text: str,
        voice_id: str,
        speed: float,
        output_format: str,
    ) -> TTSResult:
        """Synthesize audio on Windows via System.Speech.Synthesis."""
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf_wav:
            wav_path = tf_wav.name
        with tempfile.NamedTemporaryFile(suffix=".txt", delete=False, mode="w", encoding="utf-8") as tf_txt:
            tf_txt.write(text)
            txt_path = tf_txt.name

        try:
            rate = int((speed - 1.0) * 10)
            rate = max(-10, min(10, rate))

            voice_select = f"$s.SelectVoice('{voice_id}');" if voice_id and voice_id != "default" else ""

            ps_script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.Rate = {rate}; "
                f"{voice_select} "
                f"$s.SetOutputToWaveFile('{wav_path}'); "
                f"$text = [System.IO.File]::ReadAllText('{txt_path}', [System.Text.Encoding]::UTF8); "
                "$s.Speak($text); "
                "$s.Dispose()"
            )

            cmd = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps_script]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode != 0:
                logger.warning("Windows System.Speech synthesis failed: %s", res.stderr)
                raise RuntimeError(f"Windows TTS failed: {res.stderr.strip()}")

            if not os.path.exists(wav_path) or os.path.getsize(wav_path) == 0:
                raise RuntimeError("Windows TTS produced empty audio file")

            audio_data = Path(wav_path).read_bytes()
            return TTSResult(
                audio=audio_data,
                format="wav",
                voice_id=voice_id or "default",
                sample_rate=22050,
                duration_seconds=max(0.5, len(text.split()) * 0.35),
            )
        finally:
            for p in (wav_path, txt_path):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass

    def _synthesize_darwin(
        self,
        text: str,
        voice_id: str,
        speed: float,
        output_format: str,
    ) -> TTSResult:
        """Synthesize audio on macOS via say command."""
        with tempfile.NamedTemporaryFile(suffix=".aiff", delete=False) as tf:
            aiff_path = tf.name

        try:
            cmd = ["say", "-o", aiff_path]
            if voice_id and voice_id != "default":
                cmd.extend(["-v", voice_id])
            if speed != 1.0:
                wpm = int(175 * speed)
                cmd.extend(["-r", str(wpm)])
            cmd.append(text)

            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode != 0:
                raise RuntimeError(f"macOS say failed: {res.stderr.strip()}")

            audio_data = Path(aiff_path).read_bytes()
            return TTSResult(
                audio=audio_data,
                format="aiff",
                voice_id=voice_id or "default",
                duration_seconds=max(0.5, len(text.split()) * 0.35),
            )
        finally:
            if os.path.exists(aiff_path):
                try:
                    os.remove(aiff_path)
                except OSError:
                    pass

    def _synthesize_linux(
        self,
        text: str,
        voice_id: str,
        speed: float,
        output_format: str,
    ) -> TTSResult:
        """Synthesize audio on Linux via espeak."""
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tf:
            wav_path = tf.name

        try:
            if shutil.which("espeak"):
                cmd = ["espeak", "-w", wav_path]
                if voice_id and voice_id != "default":
                    cmd.extend(["-v", voice_id])
                if speed != 1.0:
                    wpm = int(175 * speed)
                    cmd.extend(["-s", str(wpm)])
                cmd.append(text)
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
                if res.returncode != 0:
                    raise RuntimeError(f"Linux espeak failed: {res.stderr.strip()}")
            else:
                raise RuntimeError("No supported Linux TTS command found (install espeak)")

            audio_data = Path(wav_path).read_bytes()
            return TTSResult(
                audio=audio_data,
                format="wav",
                voice_id=voice_id or "default",
                duration_seconds=max(0.5, len(text.split()) * 0.35),
            )
        finally:
            if os.path.exists(wav_path):
                try:
                    os.remove(wav_path)
                except OSError:
                    pass


__all__ = ["SystemTTSBackend"]
