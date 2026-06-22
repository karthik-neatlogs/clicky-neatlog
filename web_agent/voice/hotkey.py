"""System-wide push-to-talk via a listen-only Quartz CGEvent tap (ctrl + option).

Same approach as Clicky: a low-level, listen-only session event tap reliably detects the
modifier-only chord while the app runs in the background. Requires Accessibility / Input
Monitoring permission for whichever process runs Python.
"""

from typing import Callable, Optional

import Quartz

# The push-to-talk chord: Control + Option held together.
_CONTROL_FLAG = Quartz.kCGEventFlagMaskControl
_OPTION_FLAG = Quartz.kCGEventFlagMaskAlternate

# Escape key — used as the global "stop the current task" key.
_ESCAPE_KEYCODE = 53


class PushToTalkMonitor:
    """Calls on_press when ctrl+option goes down, on_release when it lets go.

    Optionally calls on_stop when Escape is pressed (a global abort for a running task).
    """

    def __init__(
        self,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
        on_stop: Optional[Callable[[], None]] = None,
    ):
        self.on_press = on_press
        self.on_release = on_release
        self.on_stop = on_stop
        self._chord_is_currently_held = False
        self._event_tap = None
        self._runloop_source = None

    def _handle_event(self, proxy, event_type, event, refcon):
        # macOS disables a tap that is slow or interrupted; re-enable and continue.
        if event_type in (
            Quartz.kCGEventTapDisabledByTimeout,
            Quartz.kCGEventTapDisabledByUserInput,
        ):
            if self._event_tap is not None:
                Quartz.CGEventTapEnable(self._event_tap, True)
            return event

        # Escape key press → global stop for the running task.
        if event_type == Quartz.kCGEventKeyDown and self.on_stop is not None:
            keycode = Quartz.CGEventGetIntegerValueField(
                event, Quartz.kCGKeyboardEventKeycode
            )
            if keycode == _ESCAPE_KEYCODE:
                self._safely_call(self.on_stop)
            return event

        flags = Quartz.CGEventGetFlags(event)
        chord_held_now = bool(flags & _CONTROL_FLAG) and bool(flags & _OPTION_FLAG)

        if chord_held_now and not self._chord_is_currently_held:
            self._chord_is_currently_held = True
            self._safely_call(self.on_press)
        elif not chord_held_now and self._chord_is_currently_held:
            self._chord_is_currently_held = False
            self._safely_call(self.on_release)

        # Listen-only tap: pass the event through unchanged.
        return event

    @staticmethod
    def _safely_call(callback: Callable[[], None]) -> None:
        try:
            callback()
        except Exception as callback_error:  # never let a callback kill the tap
            print(f"push-to-talk callback error: {callback_error}")

    def start(self) -> None:
        """Create the event tap and attach it to the current run loop."""
        # Input Monitoring is REQUIRED for a listen-only tap to actually receive events.
        # Without it, CGEventTapCreate still returns a port but no events are ever delivered.
        try:
            if not Quartz.CGPreflightListenEventAccess():
                # Triggers the macOS prompt / adds this app to the Input Monitoring list.
                Quartz.CGRequestListenEventAccess()
                print(
                    "⚠️  Input Monitoring is not granted yet. A permission prompt should "
                    "appear (or add this terminal under System Settings → Privacy & "
                    "Security → Input Monitoring). Grant it, then restart the voice assistant."
                )
        except Exception:
            pass

        # Watch modifier changes (for the chord) and key-downs (for the Escape stop key).
        event_mask = Quartz.CGEventMaskBit(
            Quartz.kCGEventFlagsChanged
        ) | Quartz.CGEventMaskBit(Quartz.kCGEventKeyDown)
        self._event_tap = Quartz.CGEventTapCreate(
            Quartz.kCGSessionEventTap,
            Quartz.kCGHeadInsertEventTap,
            Quartz.kCGEventTapOptionListenOnly,
            event_mask,
            self._handle_event,
            None,
        )
        if self._event_tap is None:
            raise RuntimeError(
                "Could not create the push-to-talk event tap. Grant Accessibility / Input "
                "Monitoring permission to your terminal in System Settings."
            )

        self._runloop_source = Quartz.CFMachPortCreateRunLoopSource(
            None, self._event_tap, 0
        )
        Quartz.CFRunLoopAddSource(
            Quartz.CFRunLoopGetCurrent(),
            self._runloop_source,
            Quartz.kCFRunLoopCommonModes,
        )
        Quartz.CGEventTapEnable(self._event_tap, True)

    def run_forever(self) -> None:
        """Start the tap and run the current thread's run loop (blocks)."""
        self.start()
        Quartz.CFRunLoopRun()
