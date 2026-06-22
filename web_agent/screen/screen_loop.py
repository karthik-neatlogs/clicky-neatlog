"""The screen task: capture the screen, ask Gemini, speak the answer, and point.

This is Clicky's core perception in Python: a single screenshot → vision answer →
optional cursor pointing. (Multi-turn web automation lives in the web loop instead.)
"""

from typing import Callable, Optional

from rich.console import Console

from ..brain.model import describe_and_point
from .capture import capture_main_display
from .pointing import image_pixel_to_screen_point, move_cursor_to

NarrateCallback = Optional[Callable[[str], None]]


def run_screen_task(
    question: str,
    console: Optional[Console] = None,
    narrate: NarrateCallback = None,
    do_point: bool = True,
    show_overlay: bool = False,
) -> str:
    """Answer a question about the current screen, pointing the cursor when relevant.

    Returns the spoken-style answer text. `show_overlay` flashes the blue-triangle marker
    at the target — only safe from the main thread (the one-shot --screen CLI), not the
    voice worker thread, because AppKit must run on the main thread.
    """
    console = console or Console()

    # --- PERCEIVE: capture the screen ---
    capture = capture_main_display()
    console.print(
        f"[dim]captured screen: {capture.width_in_pixels}x{capture.height_in_pixels}px[/dim]"
    )

    # --- THINK: ask Gemini to answer + locate ---
    result = describe_and_point(
        question=question,
        image_bytes=capture.png_bytes,
        image_width=capture.width_in_pixels,
        image_height=capture.height_in_pixels,
    )

    console.print(f"[green]Clicky:[/green] {result.spoken}")
    if narrate:
        narrate(result.spoken)

    # --- ACT: point the cursor at the located element ---
    if do_point and result.found:
        screen_x, screen_y = image_pixel_to_screen_point(result.x, result.y, capture)
        console.print(
            f"[blue]pointing at[/blue] {result.label or 'element'} "
            f"→ image ({result.x},{result.y}) → screen ({screen_x:.0f},{screen_y:.0f})"
        )
        move_cursor_to(screen_x, screen_y)
        if show_overlay:
            # Lazy import so non-overlay use never touches AppKit.
            from ..overlay.cursor_marker import show_marker_at

            show_marker_at(screen_x, screen_y)

    return result.spoken
