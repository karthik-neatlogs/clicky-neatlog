"""The menu-bar shell + companion (Steps 1-7).

A menu-bar-only app (no dock icon, no window) using rumps. Shows status + live permissions,
and runs the push-to-talk companion: hold ctrl+option, speak, and Clicky looks at your
screen, answers by voice, and points the cursor.
"""

import rumps

from . import permissions
from .companion import ClickyCompanion
from .overlay import ClickyOverlay


class ClickyMenuBarApp(rumps.App):
    """The menu-bar icon + dropdown menu. The home base for everything else."""

    def __init__(self):
        super().__init__(name="Clicky", title="◣", quit_button=None)

        self.status_menu_item = rumps.MenuItem("● Ready")
        self.permission_menu_items = {
            label: rumps.MenuItem(label) for label in permissions.all_permission_statuses()
        }
        self.hint_menu_item = rumps.MenuItem("Hold ⌃⌥ (control+option) to talk")

        # Toggle: always-visible cursor vs. transient (appears only during interactions).
        self.show_cursor_menu_item = rumps.MenuItem(
            "Show Clicky cursor", callback=self._on_toggle_show_cursor
        )
        self.show_cursor_menu_item.state = 1  # checked = always visible (default)

        self.menu = [
            self.status_menu_item,
            self.hint_menu_item,
            None,
            self.show_cursor_menu_item,
            None,
            *self.permission_menu_items.values(),
            rumps.MenuItem("Grant missing permissions", callback=self._on_grant_permissions),
            None,
            rumps.MenuItem("Quit Clicky", callback=rumps.quit_application),
        ]

        # The companion reports its state from a worker thread; we stash it here and apply
        # it on the main thread via a timer (mutating the menu off-thread is unsafe).
        self._pending_status: str | None = None
        self.overlay = ClickyOverlay()
        self.companion = ClickyCompanion(
            on_status=self._report_status_from_any_thread, overlay=self.overlay
        )

        self._refresh_permission_items()
        self._permission_timer = rumps.Timer(self._on_permission_tick, 3)
        self._permission_timer.start()
        self._status_timer = rumps.Timer(self._on_status_tick, 0.2)
        self._status_timer.start()

        # Build the overlay window and start the companion AFTER launch, on the main thread
        # (AppKit windows must be created once the app's run loop is up). One-shot timer.
        self._startup_timer = rumps.Timer(self._on_startup, 0.6)
        self._startup_timer.start()

    def _on_startup(self, _timer) -> None:
        self._startup_timer.stop()
        self.overlay.build()  # create the transparent blue-triangle window
        self.companion.start()  # worker thread + ctrl+option hotkey on this run loop

    def _on_toggle_show_cursor(self, menu_item) -> None:
        # Flip the check and switch the overlay between always-on and transient.
        menu_item.state = 0 if menu_item.state else 1
        self.overlay.set_always_visible(bool(menu_item.state))

    # --- status (thread-safe) ---

    def _report_status_from_any_thread(self, status_text: str) -> None:
        # Called from the companion's worker/hotkey threads; just record it.
        self._pending_status = status_text

    def _on_status_tick(self, _timer) -> None:
        if self._pending_status is not None:
            self.status_menu_item.title = f"● {self._pending_status}"
            self._pending_status = None

    # --- permissions ---

    def _refresh_permission_items(self) -> None:
        for label, is_granted in permissions.all_permission_statuses().items():
            mark = "✅" if is_granted else "❌"
            self.permission_menu_items[label].title = f"{mark}  {label}"

    def _on_permission_tick(self, _timer) -> None:
        self._refresh_permission_items()

    def _on_grant_permissions(self, _menu_item) -> None:
        permissions.request_all_missing()
        self._refresh_permission_items()
        if all(permissions.all_permission_statuses().values()):
            rumps.alert("Permissions", "All set — Clicky has everything it needs. ✅")
        else:
            rumps.alert(
                title="Permissions",
                message=(
                    "If a prompt didn't appear, enable the missing ones in\n"
                    "System Settings → Privacy & Security, then quit and reopen Clicky.\n\n"
                    "(Input Monitoring in particular usually needs a restart to take effect.)"
                ),
            )


def run() -> None:
    """Launch the menu-bar app (blocks, running the macOS event loop)."""
    ClickyMenuBarApp().run()
