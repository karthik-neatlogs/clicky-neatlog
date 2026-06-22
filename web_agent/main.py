"""CLI entry point.

Web automation (Phase 1):
    poetry run python -m web_agent.main "search Google for 'playwright python' and open the first result"
    poetry run python -m web_agent.main --headless "go to example.com and click the more information link"

Screen understanding + pointing (Phase 2):
    poetry run python -m web_agent.main --screen "what's on my screen right now?"
    poetry run python -m web_agent.main --screen "point at the close button of the front window"

Native macOS app control (Phase 5):
    poetry run python -m web_agent.main --native "open System Settings and turn on Dark Mode"

Hands-free voice assistant (Phase 3+4, unifies everything):
    poetry run python -m web_agent.main --voice
"""

import argparse

from rich.console import Console

from . import config


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal agent (Gemini brain).")
    parser.add_argument(
        "task",
        nargs="*",
        help="The task/question, in plain English. Omit when using --voice.",
    )
    parser.add_argument(
        "--voice",
        action="store_true",
        help="Voice mode: hands-free push-to-talk (ctrl+option), routed to web/screen/native.",
    )
    parser.add_argument(
        "--screen",
        action="store_true",
        help="Screen mode: look at the current screen, answer, and point the cursor (Clicky-style).",
    )
    parser.add_argument(
        "--native",
        action="store_true",
        help="Native mode: control the frontmost macOS app via the Accessibility API.",
    )
    parser.add_argument(
        "--own-browser",
        action="store_true",
        help="Web mode only: use Playwright's bundled Chromium instead of attaching to your real Chrome.",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="Web mode only (with --own-browser): run the browser without a visible window.",
    )
    parser.add_argument(
        "--no-point",
        action="store_true",
        help="Screen mode only: answer but do not move the cursor.",
    )
    parser.add_argument(
        "--step",
        action="store_true",
        help="Web mode only: pause and ask you to approve/redirect before every action.",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=config.MAX_STEPS,
        help="Web mode only: maximum agent steps before stopping.",
    )
    arguments = parser.parse_args()
    console = Console()

    # Voice mode is hands-free and takes no task argument.
    if arguments.voice:
        from .voice.assistant import VoiceAssistant

        VoiceAssistant().run()
        return

    goal = " ".join(arguments.task).strip()
    if not goal:
        parser.error("a task is required unless you use --voice")
    console.print(f"[bold green]Task:[/bold green] {goal}")

    if arguments.screen:
        _run_screen_mode(goal, console, do_point=not arguments.no_point)
    elif arguments.native:
        _run_native_mode(goal, console)
    else:
        _run_web_mode(
            goal,
            console,
            use_cdp=not arguments.own_browser,
            headless=arguments.headless,
            max_steps=arguments.max_steps,
            step_mode=arguments.step,
        )


def _run_web_mode(
    goal: str,
    console: Console,
    use_cdp: bool,
    headless: bool,
    max_steps: int,
    step_mode: bool = False,
) -> None:
    # Imported lazily so screen mode does not require Playwright to be launched.
    from .brain.agent_loop import run_web_task
    from .web.browser import Browser

    browser = Browser(headless=headless, use_cdp=use_cdp)
    page = browser.start()
    try:
        result = run_web_task(
            goal=goal,
            page=page,
            max_steps=max_steps,
            console=console,
            step_mode=step_mode,
        )
        console.print(f"\n[bold green]RESULT:[/bold green] {result}")
    finally:
        browser.stop()


def _run_screen_mode(goal: str, console: Console, do_point: bool) -> None:
    # Imported lazily so web mode does not require the macOS Quartz frameworks.
    from .screen.screen_loop import run_screen_task

    # The one-shot CLI runs on the main thread, so the AppKit overlay marker is safe here.
    run_screen_task(question=goal, console=console, do_point=do_point, show_overlay=do_point)


def _run_native_mode(goal: str, console: Console) -> None:
    from .native.native_loop import run_native_task

    result = run_native_task(goal=goal, console=console)
    console.print(f"\n[bold green]RESULT:[/bold green] {result}")


if __name__ == "__main__":
    main()
