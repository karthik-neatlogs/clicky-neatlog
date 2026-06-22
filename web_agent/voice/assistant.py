"""The voice assistant: the unified, hands-free entry point.

Flow per utterance:
    hold ctrl+option → record → release → ElevenLabs STT → router →
    web / screen / native task (with spoken narration) → ElevenLabs TTS summary

Threading model: the push-to-talk tap runs the run loop on the main thread. Captured
audio is pushed onto a queue and processed by a SINGLE worker thread. Keeping all task
work (especially the Playwright browser) on one thread avoids cross-thread issues with
Playwright's sync API.
"""

import queue
import threading
import time

from rich.console import Console

from .. import config
from ..brain.model import classify_request
from ..safety.guards import request_stop
from ..screen.screen_loop import run_screen_task
from .hotkey import PushToTalkMonitor
from .recorder import MicrophoneRecorder
from .stt import transcribe
from .tts import speak


class VoiceAssistant:
    """Hands-free assistant driven by a push-to-talk hotkey."""

    def __init__(self):
        self.console = Console()
        self.recorder = MicrophoneRecorder()
        self.audio_queue: "queue.Queue[bytes]" = queue.Queue()

        # Web browser is created lazily ON THE WORKER THREAD and reused across tasks.
        self._browser = None
        self._page = None

    # --- hotkey callbacks (run on the main/run-loop thread) ---

    def _on_press(self) -> None:
        self.console.print("[yellow]● listening… (hold ctrl+option)[/yellow]")
        self.recorder.start()

    def _on_release(self) -> None:
        audio_bytes = self.recorder.stop()
        self.console.print("[dim]… processing[/dim]")
        # Hand off to the worker; never block the run loop.
        self.audio_queue.put(audio_bytes)

    def _on_stop(self) -> None:
        # Escape pressed: ask the running task to abort at its next safe point.
        self.console.print("[red]⎋ stop requested[/red]")
        request_stop()

    # --- voice-based human-in-the-loop: speak the question, listen for the answer ---

    def _voice_ask(self, question: str, options=None):
        """Ask the human a question OUT LOUD and capture their spoken answer.

        Returns the transcribed answer (possibly empty), so the agent loop's
        proceed/stop/redirect logic works the same as in the typed CLI handler.
        """
        spoken_question = question
        if options:
            spoken_question += " your options are: " + "; ".join(
                f"{index + 1}, {label}" for index, label in enumerate(options)
            )

        self.console.print(f"[magenta bold]🔊 asking you:[/magenta bold] {question}")
        if options:
            for index, label in enumerate(options, start=1):
                self.console.print(f"   [cyan]{index}[/cyan]. {label}")

        speak(spoken_question)
        speak("please answer now.")

        # Listen for a fixed window, then transcribe the spoken answer.
        self.console.print(
            f"[yellow]● listening for your answer ({int(config.VOICE_ANSWER_WINDOW_SECONDS)}s)…[/yellow]"
        )
        self.recorder.start()
        time.sleep(config.VOICE_ANSWER_WINDOW_SECONDS)
        answer_audio = self.recorder.stop()
        answer_text = transcribe(answer_audio, "answer.wav") if answer_audio else ""
        self.console.print(f"[magenta]you said:[/magenta] {answer_text!r}")

        # If they spoke a bare number, map it to the matching option.
        if options:
            digits = "".join(ch for ch in answer_text if ch.isdigit())
            if digits:
                chosen_index = int(digits) - 1
                if 0 <= chosen_index < len(options):
                    return options[chosen_index]
        return answer_text

    # --- worker thread: process one utterance at a time ---

    def _worker_loop(self) -> None:
        while True:
            audio_bytes = self.audio_queue.get()
            try:
                self._process_utterance(audio_bytes)
            except Exception as processing_error:
                self.console.print(f"[red]error:[/red] {processing_error}")
                speak("sorry, something went wrong.")
            finally:
                self.audio_queue.task_done()

    def _process_utterance(self, audio_bytes: bytes) -> None:
        if not audio_bytes:
            return

        transcript = transcribe(audio_bytes, "speech.wav")
        if not transcript:
            speak("i didn't catch that.")
            return
        self.console.print(f"[bold]You:[/bold] {transcript}")

        decision = classify_request(transcript)
        self.console.print(f"[dim]route → {decision.mode} ({decision.reason})[/dim]")

        if decision.mode == "screen":
            run_screen_task(transcript, console=self.console, narrate=speak)
        elif decision.mode == "native":
            # Imported lazily so a missing AX permission doesn't break web/screen use.
            from ..native.native_loop import run_native_task

            summary = run_native_task(transcript, console=self.console, narrate=speak)
            speak(summary)
        else:  # web
            self._run_web_task(transcript)

    def _run_web_task(self, transcript: str) -> None:
        # Imported lazily so screen/native use does not require launching Playwright.
        from ..brain.agent_loop import run_web_task
        from ..web.browser import Browser

        if self._browser is None:
            # Drive the user's real Chrome via CDP (default).
            self._browser = Browser(use_cdp=True)
            self._page = self._browser.start()

        result = run_web_task(
            goal=transcript,
            page=self._page,
            max_steps=config.MAX_STEPS,
            console=self.console,
            ask_handler=self._voice_ask,  # ask questions BY VOICE, not by typing
        )
        self.console.print(f"[green]done:[/green] {result}")
        speak(result)

    # --- run ---

    def run(self) -> None:
        """Start the worker and the push-to-talk loop (blocks until Ctrl+C)."""
        worker_thread = threading.Thread(target=self._worker_loop, daemon=True)
        worker_thread.start()

        self.console.print(
            "[bold green]Clicky voice assistant ready.[/bold green] "
            "Hold [bold]ctrl+option[/bold] to talk. Press [bold]Esc[/bold] to stop a task. "
            "Ctrl+C to quit."
        )
        speak("clicky is ready. hold control and option to talk.")

        monitor = PushToTalkMonitor(
            on_press=self._on_press,
            on_release=self._on_release,
            on_stop=self._on_stop,
        )
        try:
            monitor.run_forever()
        except KeyboardInterrupt:
            self.console.print("\n[dim]shutting down…[/dim]")
            if self._browser is not None:
                self._browser.stop()
