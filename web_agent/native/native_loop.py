"""The native-app agent loop: perceive (AX tree) -> think -> act -> observe, until done.

Mirrors the web loop's shape, but the "hands" are Accessibility actions instead of
Playwright. Used for controlling desktop apps and System Settings.
"""

import time
from typing import Callable, Optional

from rich.console import Console

from ..brain.model import decide_native_action
from ..safety.guards import clear_stop, confirm, is_destructive, should_stop
from .ax_control import (
    collect_interactive_elements,
    focus_element,
    frontmost_app_element,
    is_accessibility_trusted,
    open_application,
    press_element,
    set_element_value,
)

NarrateCallback = Optional[Callable[[str], None]]

_ACCESSIBILITY_DENIED_MESSAGE = (
    "i need accessibility permission to control apps. please enable it in system "
    "settings, privacy and security, accessibility, for your terminal."
)


def _format_elements(elements: list[dict]) -> str:
    if not elements:
        return "(no interactive elements found)"
    return "\n".join(
        f"[{element['id']}] {element['role']}"
        + (f' "{element["name"]}"' if element["name"] else "")
        for element in elements
    )


def _build_state_text(goal, app_name, elements, recent_actions) -> str:
    recent_text = "\n".join(recent_actions[-6:]) if recent_actions else "(none yet)"
    return f"""GOAL: {goal}

FRONTMOST APP: {app_name}

INTERACTIVE ELEMENTS:
{_format_elements(elements)}

ACTIONS YOU HAVE ALREADY TAKEN:
{recent_text}

Decide the single next action toward the GOAL. Use action='done' when finished.
"""


def run_native_task(
    goal: str,
    max_steps: int = 15,
    console: Optional[Console] = None,
    narrate: NarrateCallback = None,
) -> str:
    """Drive the frontmost macOS app toward `goal`. Returns a final summary string."""
    console = console or Console()

    if not is_accessibility_trusted():
        console.print(f"[red]{_ACCESSIBILITY_DENIED_MESSAGE}[/red]")
        if narrate:
            narrate(_ACCESSIBILITY_DENIED_MESSAGE)
        return _ACCESSIBILITY_DENIED_MESSAGE

    clear_stop()  # fresh task; discard any prior stop signal
    recent_actions: list[str] = []

    for step_number in range(1, max_steps + 1):
        if should_stop():
            return "(stopped by user)"

        # --- PERCEIVE ---
        app_element, app_name = frontmost_app_element()
        if app_element is None:
            return "(stopped: no frontmost application)"
        elements, id_to_element = collect_interactive_elements(app_element)

        # --- THINK ---
        state_text = _build_state_text(goal, app_name, elements, recent_actions)
        try:
            action = decide_native_action(state_text)
        except Exception as model_error:
            console.print(f"  [red]model error:[/red] {model_error}")
            recent_actions.append(f"model error on step {step_number}: {model_error}")
            continue

        console.print(
            f"[cyan]Step {step_number}[/cyan] [bold]{action.action}[/bold]"
            + (f" {action.target_id}" if action.target_id else "")
            + (f" → {action.text!r}" if action.text else "")
        )
        console.print(f"  [dim]{action.thought}[/dim]")
        if narrate:
            narrate(action.thought)

        # --- TERMINAL ACTIONS ---
        if action.action == "done":
            return action.text or "(done)"
        if action.action == "ask_user":
            console.print(f"[magenta]Agent asks:[/magenta] {action.text}")
            try:
                user_answer = input("Your answer: ").strip()
            except EOFError:
                return "(stopped: needed user input)"
            recent_actions.append(f"asked user: {action.text} → {user_answer}")
            continue

        # --- SAFETY GATE ---
        target_element = id_to_element.get(action.target_id or "")
        target_name = next(
            (element["name"] for element in elements if element["id"] == action.target_id),
            "",
        )
        if action.needs_confirmation or is_destructive(action.action, target_name):
            if not confirm(
                f"{action.action} {action.target_id or ''} ({target_name}) — {action.thought}"
            ):
                recent_actions.append(f"user DECLINED: {action.action} ({target_name})")
                continue

        # --- ACT ---
        try:
            if action.action == "open_app":
                open_application(action.text or "")
                time.sleep(1.5)  # let the app come to the front before re-perceiving
            elif action.action == "press":
                if not target_element or not press_element(target_element):
                    raise RuntimeError("press failed (element missing or not pressable)")
            elif action.action == "focus":
                if not target_element or not focus_element(target_element):
                    raise RuntimeError("focus failed")
            elif action.action == "set_value":
                if not target_element or not set_element_value(target_element, action.text or ""):
                    raise RuntimeError("set_value failed")
            recent_actions.append(
                f"{action.action} {action.target_id or ''} ({target_name})"
                + (f" text={action.text!r}" if action.text else "")
            )
        except Exception as execution_error:
            console.print(f"  [red]action failed:[/red] {execution_error}")
            recent_actions.append(f"FAILED {action.action}: {execution_error}")
            continue

        time.sleep(0.4)  # small settle between native actions

    return f"(stopped: reached the step cap of {max_steps})"
