"""Human-in-the-loop interaction: how the agent asks you a question and gets an answer.

The agent loops call an `ask_handler(question, options)` whenever they need a human:
- when the model flags low confidence (ambiguous page),
- when the system detects it is stuck (repeated / failing actions),
- before every action in `--step` mode,
- on an explicit `ask_user` action.

The default handler talks to the terminal. It is tty-aware: in a non-interactive run
(e.g. a background process) it returns None, signalling "no human available" so the loops
can fall back to autonomous behavior instead of hanging.
"""

import sys
from typing import Callable, Optional

from rich.console import Console

console = Console()

# An ask handler: given a question and optional choices, return the human's answer,
# or None if no human is available (non-interactive).
AskHandler = Callable[[str, Optional[list]], Optional[str]]

# Words that mean "abort the whole task".
STOPWORDS = {"stop", "quit", "cancel", "abort", "exit", "no", "nope"}
# Words (plus empty Enter) that mean "yes, go ahead with what you proposed".
PROCEED_WORDS = {"", "y", "yes", "proceed", "go", "ok", "okay", "continue", "yep", "sure"}


def cli_ask(question: str, options: Optional[list] = None) -> Optional[str]:
    """Ask the human a question in the terminal. Returns their answer, or None if no tty.

    If `options` are given, the human can answer with a number to pick one.
    """
    if not sys.stdin.isatty():
        return None  # non-interactive: no human to ask

    console.print(f"\n[magenta bold]🧑 needs your input:[/magenta bold] {question}")
    if options:
        for option_number, option_label in enumerate(options, start=1):
            console.print(f"   [bold cyan]{option_number}[/bold cyan]. {option_label}")

    try:
        raw_answer = input("   your answer ▸ ").strip()
    except (EOFError, KeyboardInterrupt):
        return None

    # A bare number selects one of the offered options.
    if options and raw_answer.isdigit():
        chosen_index = int(raw_answer) - 1
        if 0 <= chosen_index < len(options):
            return options[chosen_index]

    return raw_answer
