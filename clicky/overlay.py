"""Steps 8-9: the blue cursor overlay.

A full-screen, transparent, click-through window that draws Clicky's blue triangle. The
triangle follows your real cursor when idle, and when Clicky points at something it flies
along a curved (bezier) arc to the target, rotates to face its travel, scales up mid-flight,
shows a label bubble, holds, then flies back. It also shows listening (bars) and processing
(spinner) states.

Threading: everything here runs on the MAIN thread (AppKit). The companion's worker thread
only sets simple request attributes (mode, point target); the main-thread animation tick
reads and animates them.

For now the overlay covers the PRIMARY display (matches the screenshot capture).
"""

import math

import AppKit
import Quartz
import rumps

# One overlay exists at a time; the NSView reads it via this module global to draw.
_active_overlay = None

_BLUE = AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.20, 0.55, 1.0, 0.97)


def _bezier_point(start, control, end, t):
    inverse = 1 - t
    x = inverse * inverse * start[0] + 2 * inverse * t * control[0] + t * t * end[0]
    y = inverse * inverse * start[1] + 2 * inverse * t * control[1] + t * t * end[1]
    return (x, y)


def _bezier_tangent(start, control, end, t):
    x = 2 * (1 - t) * (control[0] - start[0]) + 2 * t * (end[0] - control[0])
    y = 2 * (1 - t) * (control[1] - start[1]) + 2 * t * (end[1] - control[1])
    return (x, y)


def _distance(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


class _OverlayView(AppKit.NSView):
    """Draws the triangle / states / label. Reads state from the active overlay."""

    def drawRect_(self, _dirty_rect):
        AppKit.NSColor.clearColor().set()
        AppKit.NSRectFill(self.bounds())

        overlay = _active_overlay
        if overlay is None:
            return

        position_x, position_y = overlay.position

        if overlay.mode == "listening":
            self._draw_bars(position_x, position_y + 28, overlay.spinner_phase)
        elif overlay.mode == "processing":
            self._draw_spinner(position_x, position_y + 30, overlay.spinner_phase)

        self._draw_triangle(position_x, position_y, overlay.angle_degrees, overlay.scale)

        if overlay.label_alpha > 0.02 and overlay.label_text:
            self._draw_label(position_x, position_y, overlay.label_text, overlay.label_alpha)

    def _draw_triangle(self, x, y, angle_degrees, scale):
        AppKit.NSGraphicsContext.saveGraphicsState()
        transform = AppKit.NSAffineTransform.transform()
        transform.translateXBy_yBy_(x, y)
        transform.rotateByDegrees_(angle_degrees)
        transform.scaleBy_(scale)
        transform.concat()

        glow = AppKit.NSShadow.alloc().init()
        glow.setShadowColor_(
            AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.2, 0.55, 1.0, 0.85)
        )
        glow.setShadowBlurRadius_(14.0)
        glow.setShadowOffset_(AppKit.NSMakeSize(0, 0))
        glow.set()

        triangle = AppKit.NSBezierPath.bezierPath()
        triangle.moveToPoint_((0, 15))      # tip (points "up" at 0°)
        triangle.lineToPoint_((-10, -11))   # bottom-left
        triangle.lineToPoint_((10, -11))    # bottom-right
        triangle.closePath()
        _BLUE.set()
        triangle.fill()
        AppKit.NSColor.whiteColor().colorWithAlphaComponent_(0.9).set()
        triangle.setLineWidth_(1.5)
        triangle.stroke()

        AppKit.NSGraphicsContext.restoreGraphicsState()

    def _draw_bars(self, center_x, base_y, phase):
        # Listening: a row of pulsing bars (a stand-in waveform).
        _BLUE.set()
        for index in range(-2, 3):
            height = 6 + 10 * abs(math.sin(phase * 2 + index))
            rect = AppKit.NSMakeRect(center_x + index * 7 - 2, base_y, 4, height)
            AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 2, 2).fill()

    def _draw_spinner(self, center_x, center_y, phase):
        # Processing: a rotating arc.
        AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(0.2, 0.55, 1.0, 0.9).set()
        arc = AppKit.NSBezierPath.bezierPath()
        arc.setLineWidth_(3.0)
        start_angle = math.degrees(phase) % 360
        arc.appendBezierPathWithArcWithCenter_radius_startAngle_endAngle_(
            (center_x, center_y), 10, start_angle, start_angle + 270
        )
        arc.stroke()

    def _draw_label(self, x, y, text, alpha):
        font = AppKit.NSFont.systemFontOfSize_(13)
        text_color = AppKit.NSColor.whiteColor().colorWithAlphaComponent_(alpha)
        attributes = {
            AppKit.NSFontAttributeName: font,
            AppKit.NSForegroundColorAttributeName: text_color,
        }
        ns_text = AppKit.NSString.stringWithString_(text)
        text_size = ns_text.sizeWithAttributes_(attributes)

        padding = 8.0
        bubble_width = text_size.width + padding * 2
        bubble_height = text_size.height + padding * 2
        bubble_x = x + 20
        bubble_y = y - bubble_height / 2
        bubble_rect = AppKit.NSMakeRect(bubble_x, bubble_y, bubble_width, bubble_height)

        AppKit.NSColor.colorWithCalibratedRed_green_blue_alpha_(
            0.10, 0.10, 0.13, 0.92 * alpha
        ).set()
        AppKit.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            bubble_rect, 9, 9
        ).fill()
        ns_text.drawAtPoint_withAttributes_(
            (bubble_x + padding, bubble_y + padding), attributes
        )


class ClickyOverlay:
    """Owns the overlay window and drives the triangle animation on the main thread."""

    def __init__(self):
        self.position = (300.0, 300.0)
        self.angle_degrees = 0.0
        self.scale = 1.0
        self.mode = "idle"  # idle / listening / processing / responding
        self.spinner_phase = 0.0
        self.label_text = ""
        self.label_alpha = 0.0

        # Requests set from other threads (applied on the next main-thread tick).
        self._requested_mode = None
        self._requested_target = None  # (screen_x, screen_y, label) in Quartz top-left points

        self._flight = None       # active flight dict, or None
        self._hold_frames = 0     # frames to hold the label before flying back

        # Transient mode: when always_visible is False, the triangle stays hidden until an
        # interaction, fades in for it, then fades out ~1s after everything finishes.
        self.always_visible = True
        self._hide_countdown = 0
        self._hide_delay_frames = 60  # ~1s of inactivity before fading out

        self._window = None
        self._view = None
        self._tick_timer = None
        self._last_drawn_position = (0.0, 0.0)
        self._primary_height = float(Quartz.CGDisplayBounds(Quartz.CGMainDisplayID()).size.height)

    # --- public API (safe to call from any thread) ---

    def set_mode(self, mode: str) -> None:
        self._requested_mode = mode

    def set_always_visible(self, value: bool) -> None:
        """Toggle between always-on (True) and transient (False) cursor modes."""
        self.always_visible = value

    def point_at(self, screen_x: float, screen_y: float, label: str = "") -> None:
        self._requested_target = (screen_x, screen_y, label)

    # --- build + run (MAIN thread, after the app launches) ---

    def build(self) -> None:
        global _active_overlay
        _active_overlay = self

        # Make this an accessory (menu-bar agent) app so its floating windows stay above
        # the active app's windows instead of being ordered behind them.
        AppKit.NSApp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)

        screen_frame = AppKit.NSScreen.mainScreen().frame()
        window = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            screen_frame, AppKit.NSWindowStyleMaskBorderless, AppKit.NSBackingStoreBuffered, False
        )
        window.setOpaque_(False)
        window.setBackgroundColor_(AppKit.NSColor.clearColor())
        # Very high level so it floats above active app windows (and the menu bar).
        window.setLevel_(AppKit.NSScreenSaverWindowLevel)
        window.setIgnoresMouseEvents_(True)                # click-through
        window.setHasShadow_(False)
        window.setCanHide_(False)                          # don't hide when app deactivates
        window.setCollectionBehavior_(
            AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces
            | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary
            | AppKit.NSWindowCollectionBehaviorStationary
            | AppKit.NSWindowCollectionBehaviorIgnoresCycle
        )

        view = _OverlayView.alloc().initWithFrame_(
            AppKit.NSMakeRect(0, 0, screen_frame.size.width, screen_frame.size.height)
        )
        window.setContentView_(view)
        window.orderFrontRegardless()
        self._window = window
        self._view = view

        print(
            f"OVERLAY: built window screen={screen_frame.size.width}x{screen_frame.size.height} "
            f"primary_height={self._primary_height} visible={window.isVisible()} "
            f"level={window.level()}"
        )

        # 60fps animation tick on the main run loop.
        self._tick_count = 0
        self._tick_timer = rumps.Timer(self._tick, 1.0 / 60.0)
        self._tick_timer.start()

    # --- coordinate helpers ---

    def _quartz_to_view(self, screen_x, screen_y):
        # Primary display sits at view origin; flip Y from top-left to bottom-left.
        return (screen_x, self._primary_height - screen_y)

    def _mouse_view_point(self):
        event = Quartz.CGEventCreate(None)
        location = Quartz.CGEventGetLocation(event)
        return self._quartz_to_view(float(location.x), float(location.y))

    # --- the animation tick (MAIN thread) ---

    def _tick(self, _timer):
        self._tick_count += 1

        # Periodically re-assert the window on top — keeps it above app windows that
        # come forward (Cursor, browsers, etc.) instead of getting buried behind them.
        if self._window is not None and self._tick_count % 30 == 0:
            self._window.orderFrontRegardless()

        if self._requested_mode is not None:
            self.mode = self._requested_mode
            self._requested_mode = None

        self.spinner_phase = (self.spinner_phase + 0.13) % (2 * math.pi)

        # Start a new flight if one was requested and we're not mid-flight.
        if self._requested_target is not None and self._flight is None and self._hold_frames == 0:
            target_x, target_y, label = self._requested_target
            self._requested_target = None
            self._begin_flight(self.position, self._quartz_to_view(target_x, target_y), label, returning=False)

        if self._flight is not None:
            self._advance_flight()
        elif self._hold_frames > 0:
            self._hold_frames -= 1
            self.label_alpha = min(1.0, self.label_alpha + 0.15)
            if self._hold_frames == 0:
                # Fly back toward the live cursor.
                self._begin_flight(self.position, self._mouse_view_point(), "", returning=True)
        else:
            # Idle: ease the triangle toward the real cursor and fade any label.
            mouse_x, mouse_y = self._mouse_view_point()
            current_x, current_y = self.position
            self.position = (current_x + (mouse_x - current_x) * 0.28,
                             current_y + (mouse_y - current_y) * 0.28)
            self.angle_degrees = 0.0
            self.scale = 1.0
            self.label_alpha = max(0.0, self.label_alpha - 0.1)

        # --- transient visibility: fade the whole overlay in/out ---
        if self.always_visible:
            target_alpha = 1.0
        else:
            is_interacting = (
                self.mode in ("listening", "processing", "responding")
                or self._flight is not None
                or self._hold_frames > 0
                or self.label_alpha > 0.05
            )
            if is_interacting:
                target_alpha = 1.0
                self._hide_countdown = self._hide_delay_frames
            elif self._hide_countdown > 0:
                self._hide_countdown -= 1
                target_alpha = 1.0
            else:
                target_alpha = 0.0

        if self._window is not None:
            current_alpha = self._window.alphaValue()
            eased_alpha = current_alpha + (target_alpha - current_alpha) * 0.2
            self._window.setAlphaValue_(eased_alpha)

        # Only redraw when something actually changed (keeps it cheap when idle).
        if (_distance(self.position, self._last_drawn_position) > 0.4
                or self.mode in ("listening", "processing")
                or self.label_alpha > 0.02
                or self._flight is not None):
            self._last_drawn_position = self.position
            if self._view is not None:
                self._view.setNeedsDisplay_(True)

    def _begin_flight(self, start, end, label, returning):
        distance = _distance(start, end)
        midpoint = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
        arc_height = min(distance * 0.22, 90.0)
        control = (midpoint[0], midpoint[1] + arc_height)  # lift the arc upward
        total_frames = int(max(30, min(distance / 800.0 * 60.0, 80)))
        self._flight = {
            "start": start, "control": control, "end": end,
            "frame": 0, "total": total_frames, "label": label, "returning": returning,
        }
        if not returning:
            self.label_alpha = 0.0

    def _advance_flight(self):
        flight = self._flight
        flight["frame"] += 1
        linear = min(1.0, flight["frame"] / flight["total"])
        eased = linear * linear * (3 - 2 * linear)  # smoothstep

        self.position = _bezier_point(flight["start"], flight["control"], flight["end"], eased)
        tangent = _bezier_tangent(flight["start"], flight["control"], flight["end"], eased)
        self.angle_degrees = math.degrees(math.atan2(tangent[1], tangent[0])) - 90
        self.scale = 1.0 + math.sin(linear * math.pi) * 0.3

        if flight["frame"] >= flight["total"]:
            self.position = flight["end"]
            self.angle_degrees = 0.0
            self.scale = 1.0
            was_returning = flight["returning"]
            label = flight["label"]
            self._flight = None
            if not was_returning:
                self.label_text = label
                self.label_alpha = 1.0
                self._hold_frames = int(2.5 * 60)  # hold the label ~2.5s, then fly back
