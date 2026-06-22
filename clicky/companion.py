"""Steps 3-7: the companion voice flow.

The heart of Clicky: hold ctrl+option → record → transcribe → screenshot → Gemini looks
and answers (and optionally points) → speak the answer + move the cursor to the target.

Threading: the push-to-talk callbacks run on the main thread (the menu-bar run loop). The
actual work (transcribe / screenshot / Gemini / speak) runs on a single worker thread so the
menu bar never freezes. Status updates are reported via a thread-safe callback.

Reuses the already-built, already-tested modules from `web_agent`.
"""

import queue
import re
import threading
import time
from typing import Callable, Optional

from web_agent import config
from web_agent.safety.guards import clear_stop, request_stop
from web_agent.voice.hotkey import PushToTalkMonitor
from web_agent.voice.recorder import MicrophoneRecorder
from web_agent.voice.stt import transcribe
from web_agent.voice.tts import speak, stop_speaking

from AppKit import NSWorkspace

from .agent import ClickyActionAgent
from .browser_bridge import BrowserBridge
from .web_dom_agent import WebDomAgent

StatusCallback = Callable[[str], None]

# Chromium-based browsers we drive via the extension (web mode).
_BROWSER_BUNDLE_IDS = {
    "com.brave.Browser",
    "com.google.Chrome",
    "com.google.Chrome.canary",
    "org.chromium.Chromium",
    "com.microsoft.edgemac",
    "company.thebrowser.Browser",
}


def _frontmost_is_browser() -> bool:
    """True only if a supported browser is the FRONTMOST app right now."""
    frontmost = NSWorkspace.sharedWorkspace().frontmostApplication()
    return frontmost is not None and frontmost.bundleIdentifier() in _BROWSER_BUNDLE_IDS

# Sentinel put on the answer queue when the user presses Esc while we're awaiting an answer.
_STOP_SENTINEL = object()

# ElevenLabs Scribe writes non-speech sounds as (parenthesized) annotations, e.g.
# '(music)', '(footsteps)', '(background chatter)'. Strip those; if nothing real is left,
# it was background noise, not a command — so we ignore it.
_NON_SPEECH_PATTERN = re.compile(r"\([^)]*\)")


def _meaningful_speech(transcript: Optional[str]) -> str:
    """Return real spoken words, or '' if the audio was just background noise."""
    if not transcript:
        return ""
    cleaned = _NON_SPEECH_PATTERN.sub("", transcript).strip()
    return cleaned if re.search(r"[A-Za-z0-9]", cleaned) else ""


class ClickyCompanion:
    """Owns the push-to-talk hotkey, mic, and the perceive→answer→point worker."""

    def __init__(self, on_status: Optional[StatusCallback] = None, overlay=None):
        self.on_status = on_status or (lambda _status: None)
        self.overlay = overlay  # ClickyOverlay (the blue triangle), or None
        self.recorder = MicrophoneRecorder()
        self.audio_queue: "queue.Queue[bytes]" = queue.Queue()
        # When the agent asks a question, the user's NEXT push-to-talk is the answer, not a
        # new task — routed here instead of to the task queue.
        self._answer_queue: "queue.Queue" = queue.Queue()
        self._awaiting_answer = threading.Event()
        self.hotkey_monitor = PushToTalkMonitor(
            self._on_press, self._on_release, on_stop=self._on_stop
        )
        # Local bridge to the browser extension (robust DOM control of web pages).
        self.bridge = BrowserBridge()
        self._worker_thread = threading.Thread(target=self._worker_loop, daemon=True)

    def _set_overlay_mode(self, mode: str) -> None:
        if self.overlay is not None:
            self.overlay.set_mode(mode)

    # --- lifecycle (called from the menu-bar app on the main thread) ---

    def start(self) -> None:
        """Start the worker thread, the browser bridge, and the ctrl+option hotkey."""
        self._worker_thread.start()
        self.bridge.start()  # WebSocket server the browser extension connects to
        # Adds the event tap to the current (main) run loop; the menu-bar app runs that loop.
        self.hotkey_monitor.start()

    # --- hotkey callbacks (main thread) ---

    def _on_press(self) -> None:
        # Barge-in: silence Clicky so it never talks over you (a big cause of the mic
        # hearing 'music'/TTS instead of your voice). For a new command, also interrupt any
        # running task so this one takes over. (When awaiting an answer, the press is the
        # answer — don't cancel the task.)
        stop_speaking()
        if not self._awaiting_answer.is_set():
            request_stop()
        self.on_status("Listening…")
        self._set_overlay_mode("listening")
        self.recorder.start()

    def _on_release(self) -> None:
        audio_bytes = self.recorder.stop()
        if self._awaiting_answer.is_set():
            # The agent is waiting for an answer — this press IS the answer.
            self._answer_queue.put(audio_bytes)
        else:
            self.on_status("Processing…")
            self._set_overlay_mode("processing")
            self.audio_queue.put(audio_bytes)  # hand off; never block the run loop

    def _on_stop(self) -> None:
        # Esc: stop the running task, and unblock a pending question if there is one.
        request_stop()
        if self._awaiting_answer.is_set():
            self._answer_queue.put(_STOP_SENTINEL)

    # --- worker thread: one utterance at a time ---

    def _worker_loop(self) -> None:
        while True:
            audio_bytes = self.audio_queue.get()
            try:
                self._handle_utterance(audio_bytes)
            except Exception as handling_error:
                print(f"clicky error: {handling_error}")
                speak("sorry, something went wrong.")
            finally:
                self.on_status("Ready")
                self._set_overlay_mode("idle")
                self.audio_queue.task_done()

    def _handle_utterance(self, audio_bytes: bytes) -> None:
        if not audio_bytes:
            return

        transcript = _meaningful_speech(transcribe(audio_bytes, "speech.wav"))
        if not transcript:
            # Just background noise (footsteps/music/chatter) — ignore it.
            return
        print(f"You: {transcript}")

        # Run the see-and-act agent: it looks at the screen and decides what to do —
        # answer a question, point at something, or actually click/type/scroll to carry out
        # the task — asking you by voice when unsure.
        clear_stop()  # fresh task; discard any prior Esc-stop
        self.on_status("Working…")
        self._set_overlay_mode("responding")

        # Use the robust DOM agent ONLY when a browser is actually frontmost AND a tab is
        # connected. If you've switched to another app (Slack, Finder…), fall back to the
        # vision agent so it acts on what you're really looking at.
        if _frontmost_is_browser() and self.bridge.has_active_tab():
            print(f"(web mode — tab: {self.bridge.active_url()})")
            agent = WebDomAgent(
                self.bridge, overlay=self.overlay, ask=self._voice_ask, on_status=self.on_status
            )
        else:
            print("(vision mode — frontmost app is not the browser)")
            agent = ClickyActionAgent(
                overlay=self.overlay, ask=self._voice_ask, on_status=self.on_status
            )
        agent.run(transcript)

    def _voice_ask(self, question: str, options: Optional[list] = None) -> str:
        """Ask the user a question out loud, then capture their PUSH-TO-TALK answer.

        Reliable because the user controls exactly when they speak (hold ctrl+option),
        instead of a blind timed window that kept catching background noise.
        """
        spoken = question
        if options:
            spoken += " options are: " + ", ".join(options)
        speak(spoken)
        speak("hold control and option, then tell me.")

        self.on_status("Waiting for your answer…")
        self._set_overlay_mode("idle")

        # The next push-to-talk release (or Esc) lands on the answer queue.
        self._awaiting_answer.set()
        try:
            answer_audio = self._answer_queue.get(timeout=90)
        except queue.Empty:
            answer_audio = b""
        finally:
            self._awaiting_answer.clear()

        self.on_status("Working…")
        self._set_overlay_mode("responding")

        if answer_audio is _STOP_SENTINEL:
            return "stop"
        answer_text = _meaningful_speech(
            transcribe(answer_audio, "answer.wav") if answer_audio else ""
        )
        print(f"(your answer) {answer_text!r}")
        return answer_text
