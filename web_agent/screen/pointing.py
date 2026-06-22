"""Map a model's screenshot-pixel coordinate to the screen, and move the cursor there.

This is the Python equivalent of Clicky's blue-cursor pointing: instead of an animated
overlay (that is Phase 6), we glide the real macOS cursor to the target so it visibly
"points" at the element. The pixel→point conversion handles Retina scaling.
"""

import time

import Quartz

from .capture import DisplayCapture


def image_pixel_to_screen_point(
    x_in_pixels: float,
    y_in_pixels: float,
    capture: DisplayCapture,
) -> tuple[float, float]:
    """Convert a screenshot pixel coordinate to a global screen point (Quartz space)."""
    # Clamp into the screenshot bounds first.
    clamped_x = max(0.0, min(float(x_in_pixels), float(capture.width_in_pixels)))
    clamped_y = max(0.0, min(float(y_in_pixels), float(capture.height_in_pixels)))

    # Scale pixels -> points (Retina-safe), then offset by the display's global origin.
    screen_x = capture.origin_x_in_points + (
        clamped_x / capture.width_in_pixels
    ) * capture.width_in_points
    screen_y = capture.origin_y_in_points + (
        clamped_y / capture.height_in_pixels
    ) * capture.height_in_points
    return screen_x, screen_y


def current_cursor_point() -> tuple[float, float]:
    """Return the current cursor position in global screen points (top-left origin)."""
    event = Quartz.CGEventCreate(None)
    location = Quartz.CGEventGetLocation(event)
    return float(location.x), float(location.y)


def move_cursor_to(
    screen_x: float,
    screen_y: float,
    glide: bool = True,
    steps: int = 40,
    duration_seconds: float = 0.5,
) -> None:
    """Move the real cursor to a screen point, optionally gliding for a visible "fly to"."""
    if not glide:
        Quartz.CGWarpMouseCursorPosition(Quartz.CGPointMake(screen_x, screen_y))
        return

    start_x, start_y = current_cursor_point()
    for step_index in range(1, steps + 1):
        progress = step_index / steps
        # Smoothstep easing for an ease-in / ease-out feel.
        eased = progress * progress * (3 - 2 * progress)
        interpolated_x = start_x + (screen_x - start_x) * eased
        interpolated_y = start_y + (screen_y - start_y) * eased
        Quartz.CGWarpMouseCursorPosition(
            Quartz.CGPointMake(interpolated_x, interpolated_y)
        )
        time.sleep(duration_seconds / steps)
