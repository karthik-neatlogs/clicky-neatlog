"""Full-screen screenshot capture + the display geometry needed to map coordinates back.

We capture the actual pixels with `mss`, and read the display's geometry in *points*
from Quartz. Keeping both lets us correctly convert a model's pixel coordinate to a
real on-screen location even on Retina displays (where pixels != points).
"""

from dataclasses import dataclass

import mss
import mss.tools
import Quartz


@dataclass
class DisplayCapture:
    """A screenshot plus everything needed to map image pixels to screen points."""

    png_bytes: bytes
    width_in_pixels: int
    height_in_pixels: int
    # The display's global position and size, in AppKit/Quartz *points* (top-left origin).
    origin_x_in_points: float
    origin_y_in_points: float
    width_in_points: float
    height_in_points: float


def capture_main_display() -> DisplayCapture:
    """Capture the primary display and bundle it with its point-space geometry."""
    with mss.mss() as screen_capturer:
        # monitors[0] is the union of all displays; monitors[1] is the primary display.
        primary_monitor = screen_capturer.monitors[1]
        raw_screenshot = screen_capturer.grab(primary_monitor)
        png_bytes = mss.tools.to_png(raw_screenshot.rgb, raw_screenshot.size)
        width_in_pixels, height_in_pixels = raw_screenshot.size

    main_display_bounds = Quartz.CGDisplayBounds(Quartz.CGMainDisplayID())

    return DisplayCapture(
        png_bytes=png_bytes,
        width_in_pixels=width_in_pixels,
        height_in_pixels=height_in_pixels,
        origin_x_in_points=float(main_display_bounds.origin.x),
        origin_y_in_points=float(main_display_bounds.origin.y),
        width_in_points=float(main_display_bounds.size.width),
        height_in_points=float(main_display_bounds.size.height),
    )
