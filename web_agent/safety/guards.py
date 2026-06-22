"""Safety guards. Especially important because the agent runs on your real logged-in accounts.

Two layers of protection before any action executes:
1. The model self-flags risky actions via needs_confirmation.
2. We independently scan the action + target element text for destructive keywords.

If either fires, we ask the human to approve before proceeding.
"""

import re
import threading

from rich.console import Console

console = Console()

# --- Cooperative cancellation (the "stop key") ---
# The agent loops check should_stop() each iteration and bail cleanly when it is set.
# In voice mode, pressing Escape sets this; in CLI modes, Ctrl+C also works.
_stop_event = threading.Event()


def request_stop() -> None:
    """Signal all running agent loops to stop at the next safe point."""
    _stop_event.set()


def clear_stop() -> None:
    """Reset the stop signal (call at the start of a new task)."""
    _stop_event.clear()


def should_stop() -> bool:
    """Whether a stop has been requested."""
    return _stop_event.is_set()

# Words that indicate an irreversible or money/identity-affecting action.
_DESTRUCTIVE_PATTERN = re.compile(
    r"\b("
    r"buy|purchase|pay|payment|checkout|place\s+order|order\s+now|complete\s+purchase|"
    r"delete|remove|trash|discard|"
    r"send|submit|confirm|publish|post\b|"
    r"sign\s+out|log\s+out|unsubscribe|deactivate|delete\s+account|"
    r"transfer|withdraw|wire|"
    r"book\s+now|reserve|reserve\s+now"
    r")\b",
    re.IGNORECASE,
)


def is_destructive(action_kind: str, element_name: str = "") -> bool:
    """Heuristic: does this action look irreversible based on its target's text?"""
    blob = f"{action_kind} {element_name}".strip()
    return bool(_DESTRUCTIVE_PATTERN.search(blob))


def confirm(prompt_text: str) -> bool:
    """Ask the human to approve a risky action. Defaults to NO on empty/EOF input."""
    console.print(f"[yellow]⚠ Confirmation needed:[/yellow] {prompt_text}")
    try:
        answer = input("Proceed? [y/N]: ").strip().lower()
    except EOFError:
        return False
    return answer in ("y", "yes")
