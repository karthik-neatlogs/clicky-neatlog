"""Step A: synthetic input — the primitive that lets Clicky actually *act* in any app.

Posts real mouse/keyboard events with CoreGraphics, so a click here behaves exactly like
a human click in whatever app is under the cursor. Coordinates are global screen points
(top-left origin, the same space `image_pixel_to_screen_point` produces).

Requires Accessibility permission (to control other apps).
"""

import time

import Quartz

_LEFT_BUTTON = Quartz.kCGMouseButtonLeft
_HID_TAP = Quartz.kCGHIDEventTap


def click(screen_x: float, screen_y: float, double: bool = False) -> None:
    """Move to (screen_x, screen_y) and left-click. Set double=True for a double-click."""
    point = Quartz.CGPointMake(screen_x, screen_y)

    move_event = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, point, _LEFT_BUTTON)
    Quartz.CGEventPost(_HID_TAP, move_event)
    time.sleep(0.04)

    click_count = 2 if double else 1
    for current_click in range(click_count):
        down_event = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseDown, point, _LEFT_BUTTON)
        up_event = Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventLeftMouseUp, point, _LEFT_BUTTON)
        # Tell the OS this is the Nth click in a sequence (needed for real double-clicks).
        Quartz.CGEventSetIntegerValueField(down_event, Quartz.kCGMouseEventClickState, current_click + 1)
        Quartz.CGEventSetIntegerValueField(up_event, Quartz.kCGMouseEventClickState, current_click + 1)
        Quartz.CGEventPost(_HID_TAP, down_event)
        Quartz.CGEventPost(_HID_TAP, up_event)
        time.sleep(0.03)


def type_text(text: str) -> None:
    """Type a string into the focused field, character by character."""
    for character in text:
        down_event = Quartz.CGEventCreateKeyboardEvent(None, 0, True)
        Quartz.CGEventKeyboardSetUnicodeString(down_event, len(character), character)
        Quartz.CGEventPost(_HID_TAP, down_event)
        up_event = Quartz.CGEventCreateKeyboardEvent(None, 0, False)
        Quartz.CGEventKeyboardSetUnicodeString(up_event, len(character), character)
        Quartz.CGEventPost(_HID_TAP, up_event)
        time.sleep(0.01)


def press_key(key_code: int) -> None:
    """Press and release a key by its virtual key code (e.g. 36 = Return, 53 = Escape)."""
    down_event = Quartz.CGEventCreateKeyboardEvent(None, key_code, True)
    Quartz.CGEventPost(_HID_TAP, down_event)
    up_event = Quartz.CGEventCreateKeyboardEvent(None, key_code, False)
    Quartz.CGEventPost(_HID_TAP, up_event)
    time.sleep(0.02)


# A few common keys by name → virtual key code.
KEY_CODES = {"return": 36, "enter": 36, "tab": 48, "space": 49, "escape": 53, "delete": 51}


def press_named_key(name: str) -> bool:
    """Press a key by friendly name (return/tab/escape/…). Returns False if unknown."""
    key_code = KEY_CODES.get(name.strip().lower())
    if key_code is None:
        return False
    press_key(key_code)
    return True


def scroll(vertical_amount: int) -> None:
    """Scroll vertically. Positive scrolls down, negative scrolls up (in pixels)."""
    scroll_event = Quartz.CGEventCreateScrollWheelEvent(
        None, Quartz.kCGScrollEventUnitPixel, 1, -vertical_amount
    )
    Quartz.CGEventPost(_HID_TAP, scroll_event)
