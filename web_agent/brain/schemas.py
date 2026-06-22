"""Structured action schemas the model must return.

Forcing the model to emit exactly one of these per turn is what keeps the agent
reliable: instead of free-form prose, Gemini returns a single, validated next action.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class WebAction(BaseModel):
    """A single next action for the web (Playwright) loop."""

    thought: str = Field(
        description="One short sentence of reasoning for this single next action."
    )
    action: Literal["click", "type", "navigate", "scroll", "wait", "done", "ask_user"] = Field(
        description="The kind of action to perform next."
    )
    target_id: Optional[str] = Field(
        default=None,
        description="The id of the element to act on, taken from the page snapshot (e.g. 'e3'). Required for click and type.",
    )
    text: Optional[str] = Field(
        default=None,
        description="For 'type': the text to enter. For 'navigate': the full URL. For 'done': the answer/summary. For 'ask_user': the question.",
    )
    needs_confirmation: bool = Field(
        default=False,
        description="True if this action is risky or irreversible (buy, send, delete, submit payment, post).",
    )
    confidence: Literal["high", "medium", "low"] = Field(
        default="high",
        description="Your confidence that this is the right next action. Use 'low' when the page is confusing, the wizard/flow state is unclear, or several options look equally plausible — that will pause and ask the human.",
    )
    options: list[str] = Field(
        default_factory=list,
        description="When you are unsure or asking the user, the short labels of the plausible choices you are deciding between (e.g. ['Start fresh', 'From template']). Empty when you are confident.",
    )


class RouteDecision(BaseModel):
    """Which capability should handle a spoken request."""

    mode: Literal["web", "screen", "native"] = Field(
        description=(
            "'web' for anything on a website or web app (search, browse, gmail, youtube, "
            "booking). 'screen' for questions about what is currently on the user's screen or "
            "requests to point at/locate something on screen. 'native' for controlling a macOS "
            "desktop app or system setting (open an app, click a menu, toggle a setting)."
        )
    )
    reason: str = Field(description="A brief reason for the chosen mode.")


class NativeAction(BaseModel):
    """A single next action for the native-app (Accessibility) loop."""

    thought: str = Field(description="One short sentence of reasoning for this action.")
    action: Literal["press", "focus", "set_value", "open_app", "done", "ask_user"] = Field(
        description="The kind of native action to perform next."
    )
    target_id: Optional[str] = Field(
        default=None,
        description="The id of the accessibility element to act on, from the element list (e.g. 'a5').",
    )
    text: Optional[str] = Field(
        default=None,
        description="For 'set_value': the value to set. For 'open_app': the app name. For 'done'/'ask_user': the message.",
    )
    needs_confirmation: bool = Field(
        default=False,
        description="True if this action is risky or irreversible.",
    )


class WebPlan(BaseModel):
    """An up-front plan for a web task — a checklist that keeps the agent from wandering."""

    steps: list[str] = Field(
        description=(
            "An ordered checklist of concrete UI sub-steps to accomplish the task on this "
            "web app, e.g. ['click the + Eval button (top-right)', 'choose Human Eval', "
            "'set frequency to Once', 'ask the user for the evaluator email', 'click Create']. "
            "Keep it specific to the visible UI, 4-10 steps. Include an 'ask the user for X' "
            "step for any value you don't have (emails, names)."
        )
    )


class ClickyAction(BaseModel):
    """One next action for Clicky's see-and-act agent loop (controls any app)."""

    thought: str = Field(description="One short sentence of reasoning for this next action.")
    speak: str = Field(
        default="",
        description="What to say to the user out loud (lowercase, warm, conversational — it's read aloud). For 'done', the final summary. Empty if nothing to say.",
    )
    action: Literal[
        "click", "double_click", "type", "key", "scroll", "point", "ask_user", "done"
    ] = Field(description="The single next action to take.")
    x: int = Field(default=0, description="X pixel coordinate in the screenshot (for click/double_click/point).")
    y: int = Field(default=0, description="Y pixel coordinate in the screenshot (for click/double_click/point).")
    text: str = Field(
        default="",
        description="For 'type': the text to type. For 'key': a key name (return/tab/escape/space/delete). For 'scroll': 'up' or 'down'. For 'ask_user': the question.",
    )
    label: str = Field(default="", description="Short label of the element being acted on (for the cursor bubble).")
    options: list[str] = Field(
        default_factory=list,
        description="Choices to offer the user when action is 'ask_user'.",
    )
    needs_confirmation: bool = Field(
        default=False,
        description="True if this action is destructive or irreversible (delete, send, purchase, submit payment, overwrite, sign out).",
    )


class ScreenPointResult(BaseModel):
    """The result of looking at a full-screen screenshot (Clicky-style understanding)."""

    spoken: str = Field(
        description="A short, conversational, spoken-style answer to the user (lowercase, no markdown)."
    )
    found: bool = Field(
        description="True if a specific on-screen element should be pointed at."
    )
    x: int = Field(
        default=0,
        description="X pixel coordinate (in the screenshot) of the element to point at. 0 if found is false.",
    )
    y: int = Field(
        default=0,
        description="Y pixel coordinate (in the screenshot) of the element to point at. 0 if found is false.",
    )
    label: str = Field(
        default="",
        description="A short label naming the element being pointed at.",
    )
