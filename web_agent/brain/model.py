"""Gemini model adapter — the ONLY place that talks to the model.

Everything else (the loop, router, web/screen/native layers) is model-agnostic. If you
ever swap Gemini for another model, only this file changes.
"""

import json
import time
from typing import Optional

from google import genai
from google.genai import types

from .. import config
from . import prompts
from .schemas import (
    ClickyAction,
    NativeAction,
    RouteDecision,
    ScreenPointResult,
    WebAction,
    WebPlan,
)

_client: Optional[genai.Client] = None

# How many times to retry a model call that returns nothing usable / errors transiently.
_MAX_MODEL_ATTEMPTS = 3


def _get_client() -> genai.Client:
    """Lazily build and cache the Gemini client."""
    global _client
    if _client is None:
        if not config.GEMINI_API_KEY:
            raise RuntimeError(
                "GEMINI_API_KEY is not set. Add it to clicky-neatlogs/.env"
            )
        _client = genai.Client(api_key=config.GEMINI_API_KEY)
    return _client


def _extract_json_text(response) -> Optional[str]:
    """Best-effort pull of JSON text from a response when .parsed is empty.

    The SDK's convenience `.text` accessor can be empty even when the candidate
    contains text parts, so we also dig into candidates ourselves.
    """
    direct_text = getattr(response, "text", None)
    if direct_text and direct_text.strip():
        return direct_text.strip()

    candidates = getattr(response, "candidates", None) or []
    for candidate in candidates:
        content = getattr(candidate, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            part_text = getattr(part, "text", None)
            if part_text and part_text.strip():
                return part_text.strip()
    return None


def _coerce_to_json_object(raw_text: str) -> dict:
    """Parse model text into a JSON object, tolerating markdown fences / stray prose.

    Even with response_mime_type='application/json', the model occasionally wraps its
    JSON in ```json ... ``` fences or adds surrounding text. We strip that and, as a
    last resort, extract the first {...} block.
    """
    text = raw_text.strip()

    # Strip ```json ... ``` or ``` ... ``` fences.
    if text.startswith("```"):
        text = text.split("```", 2)[1] if text.count("```") >= 2 else text.strip("`")
        if text.lstrip().lower().startswith("json"):
            text = text.lstrip()[4:]
        text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Last resort: grab the outermost {...} span.
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


def _finish_reason(response) -> str:
    """Return the first candidate's finish reason for diagnostics."""
    candidates = getattr(response, "candidates", None) or []
    if candidates:
        return str(getattr(candidates[0], "finish_reason", "UNKNOWN"))
    return "NO_CANDIDATES"


def decide_web_action(
    state_text: str,
    image_bytes: Optional[bytes] = None,
) -> WebAction:
    """Ask Gemini for the single next web action, as a validated WebAction.

    state_text describes the goal + current page (element list, url, recent actions).
    image_bytes is an optional screenshot for cases where the DOM is not enough.

    Retries a few times on empty/transient responses before giving up.
    """
    client = _get_client()

    contents: list = [state_text]
    if image_bytes is not None:
        contents.append(types.Part.from_bytes(data=image_bytes, mime_type="image/png"))

    request_config = types.GenerateContentConfig(
        system_instruction=prompts.WEB_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=WebAction,
        temperature=0,
    )
    return _generate_structured(client, contents, request_config, WebAction)


def describe_and_point(
    question: str,
    image_bytes: bytes,
    image_width: int,
    image_height: int,
) -> ScreenPointResult:
    """Look at a screenshot and answer the user's question, optionally pointing.

    Returns a spoken-style answer plus, when relevant, the pixel coordinates of the
    on-screen element to point at (in the screenshot's pixel space).
    """
    client = _get_client()

    prompt_text = (
        f"The screenshot is {image_width}x{image_height} pixels "
        f"(origin top-left, x rightward, y downward).\n\n"
        f"User request: {question}"
    )
    contents: list = [
        prompt_text,
        types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
    ]

    request_config = types.GenerateContentConfig(
        system_instruction=prompts.SCREEN_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=ScreenPointResult,
        temperature=0,
    )
    return _generate_structured(client, contents, request_config, ScreenPointResult)


def decide_screen_action(
    task: str,
    image_bytes: bytes,
    image_width: int,
    image_height: int,
    history_text: str,
) -> ClickyAction:
    """Look at the screen and decide Clicky's single next action (click/type/ask/done/…)."""
    client = _get_client()

    prompt_text = (
        f"The screenshot is {image_width}x{image_height} pixels (origin top-left).\n\n"
        f"USER REQUEST: {task}\n\n"
        f"ACTIONS YOU HAVE ALREADY TAKEN:\n{history_text or '(none yet)'}\n\n"
        f"Decide the single next action."
    )
    contents: list = [
        prompt_text,
        types.Part.from_bytes(data=image_bytes, mime_type="image/png"),
    ]

    request_config = types.GenerateContentConfig(
        system_instruction=prompts.CLICKY_AGENT_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=ClickyAction,
        temperature=0,
    )
    return _generate_structured(client, contents, request_config, ClickyAction)


def make_web_plan(task: str, context_text: str) -> WebPlan:
    """Produce an up-front checklist for a web task (so the executor doesn't wander)."""
    client = _get_client()
    prompt_text = f"USER GOAL: {task}\n\n{context_text}\n\nProduce the step-by-step plan."
    request_config = types.GenerateContentConfig(
        system_instruction=prompts.WEB_PLANNER_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=WebPlan,
        temperature=0,
    )
    return _generate_structured(client, [prompt_text], request_config, WebPlan)


def classify_request(transcript: str) -> RouteDecision:
    """Decide whether a spoken request is a web, screen, or native task."""
    client = _get_client()
    request_config = types.GenerateContentConfig(
        system_instruction=prompts.ROUTER_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=RouteDecision,
        temperature=0,
    )
    return _generate_structured(client, [transcript], request_config, RouteDecision)


def decide_native_action(state_text: str) -> NativeAction:
    """Ask Gemini for the single next native-app action, as a validated NativeAction."""
    client = _get_client()
    request_config = types.GenerateContentConfig(
        system_instruction=prompts.NATIVE_SYSTEM_INSTRUCTION,
        response_mime_type="application/json",
        response_schema=NativeAction,
        temperature=0,
    )
    return _generate_structured(client, [state_text], request_config, NativeAction)


def _generate_structured(client, contents, request_config, schema_type):
    """Shared structured-generation call with retries and robust parsing."""
    last_error: Optional[Exception] = None
    for attempt_number in range(1, _MAX_MODEL_ATTEMPTS + 1):
        try:
            response = client.models.generate_content(
                model=config.GEMINI_MODEL,
                contents=contents,
                config=request_config,
            )

            # Preferred path: the SDK already parsed the structured object.
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, schema_type):
                return parsed

            # Fallback: parse JSON text we dig out of the response ourselves.
            raw_text = _extract_json_text(response)
            if raw_text:
                return schema_type(**_coerce_to_json_object(raw_text))

            last_error = RuntimeError(
                f"Empty model response (finish_reason={_finish_reason(response)})"
            )
        except Exception as model_error:  # transient network / API errors included
            last_error = model_error

        # Brief backoff before retrying.
        if attempt_number < _MAX_MODEL_ATTEMPTS:
            time.sleep(0.8 * attempt_number)

    raise RuntimeError(f"Gemini failed after {_MAX_MODEL_ATTEMPTS} attempts: {last_error}")
