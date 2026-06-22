"""Step C: Clicky's see-and-act agent loop.

Turns a spoken request into real actions in any app:
  screenshot → Gemini decides ONE action → (ask the user by voice if unsure / confirm if
  destructive) → perform it (click / type / scroll / point) → screenshot again → repeat
  until done.

Reuses Clicky's screenshot + coordinate mapping and the synthetic-input executor.
"""

import re
import time
from typing import Callable, Optional

from web_agent.brain.model import decide_screen_action
from web_agent.safety.guards import should_stop
from web_agent.screen.capture import capture_main_display
from web_agent.screen.pointing import image_pixel_to_screen_point
from web_agent.voice.tts import speak

from . import actions

# Words that flag an irreversible action we should confirm before doing.
_DESTRUCTIVE_PATTERN = re.compile(
    r"\b(delete|remove|trash|discard|send|submit|publish|post|buy|purchase|pay|checkout|"
    r"sign\s*out|log\s*out|overwrite|deactivate|unsubscribe)\b",
    re.IGNORECASE,
)
_YES_WORDS = {"yes", "yeah", "yep", "sure", "go ahead", "ok", "okay", "do it", "confirm", "please do"}
_STOP_WORDS = {"stop", "cancel", "quit", "never mind", "nevermind", "no", "abort"}

# Ask handler: speak a question, return the user's spoken answer (or None).
AskHandler = Callable[[str, Optional[list]], Optional[str]]
StatusCallback = Callable[[str], None]


def _looks_destructive(action) -> bool:
    blob = f"{action.label} {action.text} {action.speak}"
    return bool(_DESTRUCTIVE_PATTERN.search(blob))


def _is_yes(answer: str) -> bool:
    return answer.strip().lower() in _YES_WORDS


def _is_stop(answer: Optional[str]) -> bool:
    return answer is None or answer.strip().lower() in _STOP_WORDS


class ClickyActionAgent:
    """Runs the perceive→decide→act loop for one spoken task."""

    def __init__(
        self,
        overlay=None,
        ask: Optional[AskHandler] = None,
        on_status: Optional[StatusCallback] = None,
        max_steps: int = 12,
    ):
        self.overlay = overlay
        self.ask = ask or (lambda _question, _options=None: None)
        self.on_status = on_status or (lambda _status: None)
        self.max_steps = max_steps

    def run(self, task: str) -> str:
        history: list[str] = []

        for step_number in range(1, self.max_steps + 1):
            if should_stop():
                speak("okay, stopping.")
                return "stopped"
            capture = capture_main_display()
            history_text = "\n".join(history[-8:])
            action = decide_screen_action(
                task,
                capture.png_bytes,
                capture.width_in_pixels,
                capture.height_in_pixels,
                history_text,
            )
            print(f"Clicky[{step_number}] {action.action} ({action.label}) :: {action.speak!r}")

            if action.action == "done":
                if action.speak:
                    speak(action.speak)
                return action.speak or "done"

            if action.action == "ask_user":
                # The ask handler speaks the question itself, so don't pre-speak here.
                answer = self.ask(action.text or action.speak or "what should i do?", action.options)
                if _is_stop(answer):
                    speak("okay, stopping.")
                    return "stopped"
                history.append(f"asked: {action.text} -> user said: {answer}")
                continue

            # Narrate what it's about to do (for action steps).
            if action.speak:
                speak(action.speak)

            # Move the blue triangle to where it's about to act (visual feedback).
            if action.action in ("click", "double_click", "point"):
                screen_x, screen_y = image_pixel_to_screen_point(action.x, action.y, capture)
                if self.overlay is not None:
                    self.overlay.point_at(screen_x, screen_y, action.label or "")
                    time.sleep(0.5)  # let the triangle arrive before clicking

            # Safety: confirm destructive/irreversible actions by voice.
            if action.needs_confirmation or _looks_destructive(action):
                confirm_question = f"this will {action.action.replace('_', ' ')} {action.label or 'this'}. should i go ahead?"
                answer = self.ask(confirm_question, ["yes", "no"])
                if not (answer and _is_yes(answer)):
                    speak("okay, i won't do that.")
                    history.append(f"user DECLINED: {action.action} {action.label}")
                    continue

            # Perform the action.
            try:
                self._execute(action, capture)
                history.append(
                    f"{action.action} {action.label}".strip()
                    + (f" text={action.text!r}" if action.text else "")
                )
            except Exception as execution_error:
                print(f"action failed: {execution_error}")
                history.append(f"FAILED {action.action} {action.label}: {execution_error}")

            time.sleep(0.6)  # let the UI settle before the next screenshot

        speak("i've done what i can for now.")
        return "reached step limit"

    def _execute(self, action, capture) -> None:
        if action.action in ("click", "double_click"):
            screen_x, screen_y = image_pixel_to_screen_point(action.x, action.y, capture)
            actions.click(screen_x, screen_y, double=(action.action == "double_click"))
        elif action.action == "point":
            pass  # the triangle already moved there above
        elif action.action == "type":
            actions.type_text(action.text)
        elif action.action == "key":
            actions.press_named_key(action.text)
        elif action.action == "scroll":
            scroll_amount = 320 if action.text.strip().lower() != "up" else -320
            actions.scroll(scroll_amount)
