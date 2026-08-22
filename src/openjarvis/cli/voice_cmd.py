"""``jarvis voice`` — interactive voice conversation loop."""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Optional

import click
from rich.console import Console
from rich.markdown import Markdown

from openjarvis.core.config import load_config
from openjarvis.core.events import EventBus
from openjarvis.speech.session import VoiceSession

logger = logging.getLogger(__name__)


@click.command()
@click.option("-a", "--audio", "audio_path", default=None, type=click.Path(exists=True), help="Process a recorded audio file.")
@click.option("-p", "--prompt", "prompt_text", default=None, help="Process a text prompt and speak the response.")
@click.option("-m", "--model", "model_name", default=None, help="Model to use (defaults to auto).")
@click.option("--no-speak", is_flag=True, default=False, help="Disable audio playback.")
def voice(
    audio_path: Optional[str],
    prompt_text: Optional[str],
    model_name: Optional[str],
    no_speak: bool,
) -> None:
    """Run an interactive voice session or process voice requests."""
    console = Console(stderr=True)
    config = load_config()
    bus = EventBus(record_history=False)

    session = VoiceSession(config=config, model_name=model_name or "", bus=bus)

    # 1. Single audio file input mode
    if audio_path:
        audio_bytes = Path(audio_path).read_bytes()
        fmt = Path(audio_path).suffix.lstrip(".") or "wav"
        console.print(f"[dim]Processing audio file: {audio_path}...[/dim]")
        res = session.process_audio(audio_bytes, format=fmt, auto_speak=not no_speak)
        if not res.success:
            console.print(f"[red]Error: {res.error}[/red]")
            sys.exit(1)
        console.print(f"[bold green]User (STT):[/bold green] {res.user_text}")
        console.print()
        console.print(Markdown(res.response_text))
        console.print()
        if res.played:
            console.print("[dim]Audio played through speakers.[/dim]")
        return

    # 2. Single text prompt with voice response mode
    if prompt_text:
        res = session.process_text(prompt_text, auto_speak=not no_speak)
        if not res.success:
            console.print(f"[red]Error: {res.error}[/red]")
            sys.exit(1)
        console.print()
        console.print(Markdown(res.response_text))
        console.print()
        if res.played:
            console.print("[dim]Audio played through speakers.[/dim]")
        return

    # 3. Interactive loop
    stt_name = getattr(session.stt_backend, "backend_id", "none")
    tts_name = getattr(session.tts_backend, "backend_id", "none")
    console.print(
        f"[bold green]OpenJarvis Voice Assistant[/bold green]\n"
        f"  Model: [cyan]{session.model_name or 'auto'}[/cyan]\n"
        f"  STT:   [cyan]{stt_name}[/cyan]\n"
        f"  TTS:   [cyan]{tts_name}[/cyan]\n\n"
        "[dim]Enter text (or type /quit to exit). Responses will be spoken aloud.[/dim]\n"
    )

    while True:
        try:
            user_input = input("Voice-Prompt> ").strip()
        except (EOFError, KeyboardInterrupt):
            console.print("\n[dim]Goodbye![/dim]")
            break

        if not user_input:
            continue
        if user_input.lower() in ("/quit", "/exit", "/q", "exit", "quit"):
            console.print("[dim]Goodbye![/dim]")
            break
        if user_input.lower() == "/clear":
            session.reset()
            console.print("[dim]Session reset.[/dim]")
            continue

        try:
            res = session.process_text(user_input, auto_speak=not no_speak)
            if not res.success:
                console.print(f"[red]Error: {res.error}[/red]")
                continue
            console.print()
            console.print(Markdown(res.response_text))
            console.print()
        except KeyboardInterrupt:
            console.print("\n[dim]Interrupted.[/dim]")
        except Exception as exc:
            console.print(f"\n[red]Error: {exc}[/red]\n")


__all__ = ["voice"]
