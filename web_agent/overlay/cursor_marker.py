"""A simple transparent blue-triangle marker shown at a screen point.

This is the lightweight version of Clicky's blue cursor: a borderless, click-through,
floating window that draws a blue triangle at the target for a short time. (The fully
animated bezier-flight cursor is a future enhancement; this gives the visible "pointing"
without the heavy AppKit animation machinery.)

Coordinate note: inputs are global Quartz points (top-left origin). AppKit windows use a
bottom-left origin measured from the primary display, so we flip Y using the main display
height.
"""

import AppKit
import Quartz
from PyObjCTools import AppHelper

# Size of the marker window (points). The triangle is drawn inside this box.
_MARKER_SIZE = 44.0


class _TriangleView(AppKit.NSView):
    """An NSView that draws a downward-pointing blue triangle with a soft outline."""

    def drawRect_(self, rect):
        AppKit.NSColor.clearColor().set()
        AppKit.NSRectFill(rect)

        width = rect.size.width
        height = rect.size.height

        # A triangle pointing toward the target (tip at the top-center).
        path = AppKit.NSBezierPath.bezierPath()
        path.moveToPoint_((width * 0.5, height * 0.95))      # tip (top)
        path.lineToPoint_((width * 0.18, height * 0.18))     # bottom-left
        path.lineToPoint_((width * 0.82, height * 0.18))     # bottom-right
        path.closePath()

        AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.20, 0.55, 1.0, 0.95
        ).set()
        path.fill()

        AppKit.NSColor.whiteColor().colorWithAlphaComponent_(0.9).set()
        path.setLineWidth_(2.0)
        path.stroke()


def _primary_display_height_in_points() -> float:
    return float(Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height)


def show_marker_at(
    screen_x: float,
    screen_y: float,
    duration_seconds: float = 1.5,
) -> None:
    """Flash a blue triangle marker at a global Quartz screen point (blocking).

    Runs a short-lived AppKit event loop so the window actually draws, then closes it.
    Best-effort: any failure is swallowed so pointing still "works" via the cursor.
    """
    try:
        app = AppKit.NSApplication.sharedApplication()

        # Flip Quartz (top-left) Y into AppKit (bottom-left) Y, and center the box.
        appkit_y = _primary_display_height_in_points() - screen_y
        origin_x = screen_x - _MARKER_SIZE / 2.0
        origin_y = appkit_y - _MARKER_SIZE / 2.0
        frame = AppKit.NSMakeRect(origin_x, origin_y, _MARKER_SIZE, _MARKER_SIZE)

        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            frame,
            AppKit.NSWindowStyleMaskBorderless,
            AppKit.NSBackingStoreBuffered,
            False,
        )
        window.setOpaque_(False)
        window.setBackgroundColor_(AppKit.NSColor.clearColor())
        window.setLevel_(AppKit.NSStatusWindowLevel)  # float above normal windows
        window.setIgnoresMouseEvents_(True)           # click-through
        window.setHasShadow_(False)
        window.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorStationary
        )

        content_view = _TriangleView.alloc().initWithFrame_(
            AppKit.NSMakeRect(0, 0, _MARKER_SIZE, _MARKER_SIZE)
        )
        window.setContentView_(content_view)
        window.orderFrontRegardless()

        def stop_event_loop() -> None:
            # NSApp.stop_ only takes effect after the next event, so post a dummy one.
            app.stop_(None)
            dummy_event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                AppKit.NSEventTypeApplicationDefined,
                AppKit.NSMakePoint(0, 0),
                0,
                0,
                0,
                None,
                0,
                0,
                0,
            )
            app.postEvent_atStart_(dummy_event, True)

        # Stop the short-lived loop after `duration_seconds`, then tear down.
        AppHelper.callLater(duration_seconds, stop_event_loop)
        app.run()
        window.orderOut_(None)
    except Exception as overlay_error:  # overlay is cosmetic; never fail the task
        print(f"overlay marker error (non-fatal): {overlay_error}")
