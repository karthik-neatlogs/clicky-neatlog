"""The web agent loop: perceive -> think -> (human-in-the-loop) -> act -> observe.

Adaptive human-in-the-loop: the agent runs autonomously when it is confident, and pulls
the human in only when it needs them —
  * the model flagged low confidence (ambiguous page / unsure wizard step),
  * the system detects it is stuck (same state or same action repeating),
  * an explicit ask_user action,
  * or every action when step_mode is on.

When no human is available (non-interactive run), low-confidence asks fall back to
proceeding, while explicit asks / stuck / step-mode stop cleanly.
"""

from typing import Callable, Optional

from playwright.sync_api import Page
from rich.console import Console

from ..interaction import PROCEED_WORDS, STOPWORDS, cli_ask
from ..safety.guards import clear_stop, confirm, is_destructive, should_stop
from ..web.actions import execute_web_action
from ..web.perception import (
    format_elements_for_model,
    name_for_element_id,
    snapshot_page,
    visible_text_for_model,
)
from .model import decide_web_action

NarrateCallback = Optional[Callable[[str], None]]


def _build_state_text(goal: str, page_snapshot: dict, recent_actions: list[str]) -> str:
    """Assemble the text the model sees: goal + current page + what we've done so far."""
    elements_text = format_elements_for_model(page_snapshot["elements"])
    scroll_y = page_snapshot.get("scrollY", 0)
    scroll_height = page_snapshot.get("scrollHeight", 0)
    inner_height = page_snapshot.get("innerHeight", 0)
    more_below = (scroll_y + inner_height) < (scroll_height - 5)

    recent_actions_text = "\n".join(recent_actions[-6:]) if recent_actions else "(none yet)"
    visible_text = visible_text_for_model(page_snapshot)

    return f"""GOAL: {goal}

CURRENT URL: {page_snapshot.get('url', '')}
PAGE TITLE: {page_snapshot.get('title', '')}
MORE CONTENT BELOW (scroll to see): {more_below}

VISIBLE PAGE TEXT (read this to answer questions about page content):
{visible_text}

INTERACTIVE ELEMENTS ON THIS PAGE:
{elements_text}

ACTIONS YOU HAVE ALREADY TAKEN:
{recent_actions_text}

Decide the single next action toward the GOAL. When the goal is achieved, use action='done'
and put the answer/summary in 'text'.
"""


def run_web_task(
    goal: str,
    page: Page,
    max_steps: int,
    console: Optional[Console] = None,
    narrate: NarrateCallback = None,
    ask_handler=None,
    step_mode: bool = False,
) -> str:
    """Drive the page toward `goal`. Returns a final result/summary string."""
    console = console or Console()
    ask_handler = ask_handler or cli_ask
    clear_stop()
    recent_actions: list[str] = []
    recent_state_signatures: list[str] = []
    recent_action_keys: list[str] = []  # to detect a repeating/looping action
    consecutive_failures = 0  # actions that errored back-to-back

    for step_number in range(1, max_steps + 1):
        if should_stop():
            return "(stopped by user)"

        # --- PERCEIVE ---
        page_snapshot = snapshot_page(page)
        elements = page_snapshot["elements"]

        # --- THINK ---
        state_text = _build_state_text(goal, page_snapshot, recent_actions)
        try:
            action = decide_web_action(state_text)
        except Exception as model_error:
            console.print(f"  [red]model error:[/red] {model_error}")
            recent_actions.append(f"model error on step {step_number}: {model_error}")
            continue

        console.print(
            f"[cyan]Step {step_number}[/cyan] [bold]{action.action}[/bold]"
            + (f" {action.target_id}" if action.target_id else "")
            + (f" → {action.text!r}" if action.text else "")
            + (f"  [dim](confidence: {action.confidence})[/dim]" if action.confidence != "high" else "")
        )
        console.print(f"  [dim]{action.thought}[/dim]")
        if narrate:
            narrate(action.thought)

        # --- TERMINAL ACTIONS ---
        if action.action == "done":
            return action.text or "(done)"

        if action.action == "ask_user":
            answer = ask_handler(action.text or "What should I do next?", action.options)
            decision = _interpret_answer(answer)
            if decision == "stop" or answer is None:
                return "(stopped: you asked me to stop, or no answer was available)"
            recent_actions.append(f"you told me: {answer}")
            continue

        target_name = name_for_element_id(elements, action.target_id)

        # --- HUMAN-IN-THE-LOOP PRE-ACTION GATE ---
        # Ask before acting when in step mode, or when the model is unsure.
        if step_mode or action.confidence == "low":
            reason = "step mode" if step_mode else "I'm not fully sure here"
            gate = _confirm_or_redirect(
                ask_handler=ask_handler,
                reason=reason,
                action_kind=action.action,
                target_label=target_name or action.target_id or "",
                thought=action.thought,
                options=action.options,
                # Low confidence with no human available → proceed autonomously.
                # Step mode with no human available → stop (the human explicitly wants control).
                proceed_when_no_human=(not step_mode),
            )
            if gate == "stop":
                return "(stopped by user)"
            if gate == "redirect":
                # The human gave a different instruction; record it and re-think next step.
                recent_actions.append(f"you redirected me: {_last_redirect_text}")
                continue
            # gate == "proceed": fall through and act.

        # --- SAFETY GATE (destructive actions) ---
        if action.needs_confirmation or is_destructive(action.action, target_name):
            if not confirm(
                f"{action.action} {action.target_id or ''} ({target_name}) — {action.thought}"
            ):
                recent_actions.append(f"user DECLINED: {action.action} ({target_name})")
                continue

        # --- ACT ---
        try:
            execute_web_action(page, action)
            consecutive_failures = 0
            recent_actions.append(
                f"{action.action} {action.target_id or ''} ({target_name})"
                + (f" text={action.text!r}" if action.text else "")
            )
        except Exception as execution_error:
            consecutive_failures += 1
            console.print(f"  [red]action failed:[/red] {execution_error}")
            recent_actions.append(
                f"FAILED {action.action} {action.target_id or ''}: {execution_error}"
            )

        # --- OBSERVE + STUCK DETECTION (ask the human instead of silently quitting) ---
        recent_action_keys.append(f"{action.action}:{target_name}")
        state_signature = page_snapshot.get("url", "") + "|" + "|".join(
            sorted(element["name"] for element in elements)
        )
        recent_state_signatures.append(state_signature)

        # How often the single most-repeated action shows up in the recent window —
        # catches "trying lots of different things but going in circles".
        recent_window = recent_action_keys[-8:]
        most_repeated_action_count = max(
            (recent_window.count(key) for key in set(recent_window)), default=0
        )

        looks_stuck = (
            # same page state several steps running
            (len(recent_state_signatures) >= 4 and len(set(recent_state_signatures[-4:])) == 1)
            # the exact same action 3 times in a row
            or (len(recent_action_keys) >= 3 and len(set(recent_action_keys[-3:])) == 1)
            # several actions failed back-to-back
            or consecutive_failures >= 3
            # one action keeps recurring across the recent window (looping)
            or most_repeated_action_count >= 4
        )

        if looks_stuck:
            answer = ask_handler(
                "I seem stuck — I keep landing on the same place or repeating the same "
                "action. What should I do next? (describe the next step, or say 'stop')",
                [],
            )
            if answer is None or _interpret_answer(answer) == "stop":
                return "(stopped: stuck, and no guidance was given)"
            recent_actions.append(f"you told me (after I was stuck): {answer}")
            # Reset the detectors so the guidance gets a fair chance.
            recent_state_signatures.clear()
            recent_action_keys.clear()
            consecutive_failures = 0
            continue

    return f"(stopped: reached the step cap of {max_steps})"


# Holds the most recent redirect text so the loop can log it after _confirm_or_redirect.
_last_redirect_text = ""


def _interpret_answer(answer: Optional[str]) -> str:
    """Classify a human answer as 'stop', 'proceed', or 'redirect'."""
    if answer is None:
        return "none"
    normalized = answer.strip().lower()
    if normalized in STOPWORDS:
        return "stop"
    if normalized in PROCEED_WORDS:
        return "proceed"
    return "redirect"


def _confirm_or_redirect(
    ask_handler,
    reason: str,
    action_kind: str,
    target_label: str,
    thought: str,
    options: list,
    proceed_when_no_human: bool,
) -> str:
    """Ask the human to approve / redirect a planned action. Returns proceed/stop/redirect."""
    global _last_redirect_text

    question = (
        f"{reason}. I'm about to {action_kind} '{target_label}' ({thought}). "
        "Press Enter to proceed, type a different instruction, or say 'stop'."
    )
    answer = ask_handler(question, options)

    if answer is None:
        return "proceed" if proceed_when_no_human else "stop"

    decision = _interpret_answer(answer)
    if decision == "redirect":
        _last_redirect_text = answer.strip()
    return decision
