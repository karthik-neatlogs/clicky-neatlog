"""The robust web agent: plan-then-execute over the page you're looking at (via the extension).

Smarter than a pure reactor:
  1. On a new task it makes a PLAN (a checklist) — grounded by the live page and any saved
     playbook for this site — so it doesn't wander onto wrong buttons.
  2. It executes step-by-step against the plan, seeing the real DOM each turn (with element
     POSITIONS like @top-right, so spatial guidance like "the top-right Eval button" works).
  3. If it gets stuck it re-plans once, then asks you.
  4. On success it saves what worked to the site's playbook (memory), so next time is faster.

All actions go through the extension to the REAL DOM element — precise, no coordinate guessing.
"""

import time
from typing import Callable, Optional

from web_agent.brain.model import decide_web_action, make_web_plan
from web_agent.safety.guards import is_destructive, should_stop
from web_agent.voice.tts import speak

from . import playbooks
from .agent import _is_stop, _is_yes


def _position_label(xr, yr) -> str:
    if xr is None or yr is None:
        return ""
    horizontal = "left" if xr < 0.34 else ("right" if xr > 0.66 else "")
    vertical = "top" if yr < 0.34 else ("bottom" if yr > 0.66 else "")
    if not horizontal and not vertical:
        return "center"
    return "-".join(part for part in (vertical, horizontal) if part)


def _format_elements(elements: list) -> str:
    lines = []
    for element in elements:
        parts = [f"[{element['id']}]", f"<{element.get('tag', '')}>"]
        if element.get("role"):
            parts.append(f"role={element['role']}")
        name = element.get("name") or element.get("placeholder") or ""
        if name:
            parts.append(f'"{name}"')
        if element.get("tag") in ("input", "textarea", "select"):
            parts.append(f'value="{element.get("value")}"' if element.get("value") else "(empty)")
            if element.get("required"):
                parts.append("(required)")
        if element.get("disabled"):
            parts.append("[DISABLED]")
        position = _position_label(element.get("xr"), element.get("yr"))
        if position:
            parts.append(f"@{position}")
        lines.append(" ".join(parts))
    return "\n".join(lines) if lines else "(no interactive elements)"


def _find_element(elements: list, element_id: Optional[str]) -> Optional[dict]:
    if not element_id:
        return None
    return next((element for element in elements if element["id"] == element_id), None)


class WebDomAgent:
    """Plan-then-execute loop driving the page through the browser extension."""

    def __init__(self, bridge, overlay=None, ask=None, on_status=None, max_steps: int = 18):
        self.bridge = bridge
        self.overlay = overlay
        self.ask: Callable = ask or (lambda _q, _o=None: None)
        self.on_status: Callable = on_status or (lambda _s: None)
        self.max_steps = max_steps

    # --- planning ---

    def _page_summary(self, page: dict) -> str:
        return (
            f"CURRENT PAGE\nurl: {page.get('url', '')}\ntitle: {page.get('title', '')}\n"
            f"elements:\n{_format_elements(page.get('elements', []))}\n"
            f"visible text:\n{(page.get('visibleText', '') or '')[:1500]}"
        )

    def _make_plan(self, task: str, page: dict, playbook: str) -> list:
        context = self._page_summary(page)
        if playbook:
            domain = playbooks.domain_for(page.get("url", ""))
            context += (
                f"\n\nPLAYBOOK for {domain} (recipes learned ON THIS SITE ONLY — the element "
                f"names below apply only to {domain}, not other sites):\n{playbook}"
            )
        try:
            plan = make_web_plan(task, context).steps
        except Exception as planning_error:
            print(f"planner error: {planning_error}")
            plan = []
        if plan:
            print("PLAN: " + " | ".join(plan))
        return plan

    def _build_state(self, task: str, plan: list, page: dict, history: list) -> str:
        plan_text = "\n".join(f"{i + 1}. {step}" for i, step in enumerate(plan)) or "(no plan)"
        recent = "\n".join(history[-8:]) if history else "(none yet)"
        return f"""GOAL: {task}

PLAN (follow in order; do the next step not yet done):
{plan_text}

CURRENT URL: {page.get('url', '')}
PAGE TITLE: {page.get('title', '')}

VISIBLE PAGE TEXT:
{(page.get('visibleText', '') or '')[:2500]}

INTERACTIVE ELEMENTS (positions shown like @top-right):
{_format_elements(page.get('elements', []))}

ACTIONS YOU HAVE ALREADY TAKEN:
{recent}

Decide the single next action toward the GOAL, following the PLAN.
"""

    # --- run ---

    def run(self, task: str) -> str:
        first_page = self.bridge.scan()
        if first_page is None:
            speak("i can't read the browser page right now. make sure the clicky extension is on.")
            return "no page"

        page_url = first_page.get("url", "")
        playbook = playbooks.load_playbook(page_url)
        plan = self._make_plan(task, first_page, playbook)

        history: list[str] = []
        steps_taken: list[str] = []
        recent_action_keys: list[str] = []
        replans_used = 0
        last_clicked_id: Optional[str] = None  # to avoid re-clicking a dropdown shut

        for step_number in range(1, self.max_steps + 1):
            if should_stop():
                speak("okay, stopping.")
                return "stopped"

            page = self.bridge.scan()
            if page is None:
                speak("i lost the browser page.")
                return "no page"
            elements = page.get("elements", [])
            all_names = [f"{e['id']}:{e.get('name', '')[:22]}" for e in elements if e.get("name")]
            print(f"  [scan] {len(elements)} elements; names: {all_names[:45]}")

            try:
                action = decide_web_action(self._build_state(task, plan, page, history))
            except Exception as model_error:
                print(f"web model error: {model_error}")
                history.append(f"model error: {model_error}")
                continue

            print(f"WebDom[{step_number}] {action.action} {action.target_id or ''} :: {action.thought!r}")

            if action.action == "done":
                summary = action.text or "done."
                speak(summary)
                playbooks.save_playbook_entry(page_url, task, steps_taken)
                return summary

            if action.action == "ask_user":
                answer = self.ask(action.text or action.thought or "what should i do?", action.options)
                if _is_stop(answer):
                    speak("okay, stopping.")
                    return "stopped"
                history.append(f"you said: {answer}")
                continue

            if action.thought:
                speak(action.thought)

            target = _find_element(elements, action.target_id)
            target_name = (target.get("name") if target else "") or ""

            # Guard: clicking the SAME element twice in a row just toggles a dropdown/menu
            # shut. If it opened a menu, the options are now in the element list — pick one.
            if action.action in ("click", "double_click") and action.target_id == last_clicked_id:
                history.append(
                    f"NOTE: you already clicked '{target_name}'. If it opened a menu/dropdown, "
                    f"its options are now listed above — click the option you need (e.g. the "
                    f"specific menu item). Do NOT click '{target_name}' again; that just closes it."
                )
                last_clicked_id = None
                continue

            if self.overlay is not None and target and target.get("screen_x"):
                self.overlay.point_at(target["screen_x"], target["screen_y"], target_name[:30])

            if action.needs_confirmation or is_destructive(action.action, target_name):
                confirm_question = f"this will {action.action} {target_name or 'this'}. should i go ahead?"
                answer = self.ask(confirm_question, ["yes", "no"])
                if not (answer and _is_yes(answer)):
                    speak("okay, i won't do that.")
                    history.append(f"user DECLINED: {action.action} ({target_name})")
                    continue

            result = self._execute(action)
            last_clicked_id = (
                action.target_id if action.action in ("click", "double_click") else None
            )
            step_description = (
                f"{action.action} {target_name}".strip()
                + (f" = {action.text!r}" if action.text else "")
            )
            history.append(f"{step_description} -> {result}")
            steps_taken.append(step_description)

            # Stuck? Re-plan once, then ask the human.
            recent_action_keys.append(f"{action.action}:{action.target_id}")
            if len(recent_action_keys) >= 3 and len(set(recent_action_keys[-3:])) == 1:
                if replans_used < 1:
                    replans_used += 1
                    print("re-planning after getting stuck…")
                    plan = self._make_plan(task, page, playbook)
                    recent_action_keys.clear()
                    continue
                answer = self.ask(
                    "i'm stuck repeating the same thing. what should i do next, or say stop.", []
                )
                if _is_stop(answer):
                    speak("okay, stopping.")
                    return "stopped"
                history.append(f"you said: {answer}")
                recent_action_keys.clear()

            time.sleep(0.5)

        speak("i've done what i can for now.")
        return "reached step limit"

    def _execute(self, action):
        if action.action == "click":
            return self.bridge.click(action.target_id)
        if action.action == "type":
            return self.bridge.type_text(action.target_id, action.text or "")
        if action.action == "scroll":
            return self.bridge.scroll("down")
        if action.action == "navigate":
            return self.bridge.navigate(action.text or "")
        if action.action == "wait":
            time.sleep(1.0)
            return {"ok": True}
        return None
