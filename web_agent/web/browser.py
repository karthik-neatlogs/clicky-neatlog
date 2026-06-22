"""Playwright browser lifecycle.

Default mode drives your REAL Google Chrome over the Chrome DevTools Protocol (CDP):
- If a Chrome is already listening on the debug port, we attach to it.
- Otherwise we launch real Chrome with --remote-debugging-port on a dedicated profile
  directory and attach to that.

This means tasks run in actual Google Chrome (better than a bundled Chromium for
bot-detection and realism) with persistent logins. We never kill a Chrome we did not
start ourselves.

A fallback "own browser" mode (use_cdp=False) launches Playwright's bundled Chromium with
a persistent context, for when you don't want to touch Chrome at all.
"""

import subprocess
import time

import httpx
from playwright.sync_api import Page, sync_playwright

from .. import config


class Browser:
    """Owns the Playwright connection to a browser (real Chrome via CDP by default)."""

    def __init__(self, headless: bool = False, use_cdp: bool = True):
        self.headless = headless
        self.use_cdp = use_cdp
        self._playwright = None
        self._browser = None
        self._context = None
        self.page: Page | None = None
        # The Chrome process WE launched (so we only ever terminate our own).
        self._spawned_chrome: subprocess.Popen | None = None
        self._opened_our_own_tab = False

    # --- public lifecycle ---

    def start(self) -> Page:
        """Connect/launch and return a ready-to-use page."""
        self._playwright = sync_playwright().start()
        if self.use_cdp:
            return self._start_via_cdp()
        return self._start_via_own_chromium()

    def stop(self) -> None:
        """Disconnect cleanly. Only terminate Chrome if we launched it ourselves."""
        if self.use_cdp:
            # Tidy up only the tab we opened; never close the user's tabs/browser.
            try:
                if self._opened_our_own_tab and self.page is not None:
                    self.page.close()
            except Exception:
                pass
            try:
                if self._playwright is not None:
                    self._playwright.stop()  # disconnects the CDP session
            finally:
                if self._spawned_chrome is not None:
                    self._spawned_chrome.terminate()
        else:
            try:
                if self._context is not None:
                    self._context.close()
            finally:
                if self._playwright is not None:
                    self._playwright.stop()

    # --- CDP (real Chrome) ---

    def _start_via_cdp(self) -> Page:
        endpoint = config.BROWSER_CDP_ENDPOINT
        if not self._is_debug_endpoint_reachable(endpoint):
            self._launch_real_chrome_with_remote_debugging()
            self._wait_for_debug_endpoint(endpoint)

        self._browser = self._playwright.chromium.connect_over_cdp(endpoint)

        # Reuse the existing (real-Chrome) browser context so we share its cookies/logins.
        existing_contexts = self._browser.contexts
        self._context = (
            existing_contexts[0] if existing_contexts else self._browser.new_context()
        )

        # Open a fresh tab for the agent rather than hijacking the user's current tab.
        self.page = self._context.new_page()
        self._opened_our_own_tab = True
        return self.page

    def _launch_real_chrome_with_remote_debugging(self) -> None:
        """Spawn real Google Chrome with the debug port on a dedicated profile dir."""
        chrome_command = [
            config.CHROME_EXECUTABLE_PATH,
            f"--remote-debugging-port={config.BROWSER_CDP_PORT}",
            f"--user-data-dir={config.CHROME_USER_DATA_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "--restore-last-session=false",
        ]
        self._spawned_chrome = subprocess.Popen(
            chrome_command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    @staticmethod
    def _is_debug_endpoint_reachable(endpoint: str) -> bool:
        """Whether a Chrome DevTools endpoint is already serving on the given URL."""
        try:
            response = httpx.get(f"{endpoint}/json/version", timeout=1.0)
            return response.status_code == 200
        except Exception:
            return False

    def _wait_for_debug_endpoint(self, endpoint: str, timeout_seconds: float = 15.0) -> None:
        """Poll until Chrome's debug endpoint comes up, or raise after a timeout."""
        deadline = time.time() + timeout_seconds
        while time.time() < deadline:
            if self._is_debug_endpoint_reachable(endpoint):
                return
            time.sleep(0.25)
        raise RuntimeError(
            f"Chrome did not expose its debug endpoint at {endpoint}. "
            "Check CHROME_EXECUTABLE_PATH, or start Chrome with "
            f"--remote-debugging-port={config.BROWSER_CDP_PORT} yourself."
        )

    # --- fallback: Playwright's own bundled Chromium ---

    def _start_via_own_chromium(self) -> Page:
        self._context = self._playwright.chromium.launch_persistent_context(
            user_data_dir=config.BROWSER_PROFILE_DIR,
            headless=self.headless,
            viewport={"width": 1280, "height": 800},
            args=["--disable-blink-features=AutomationControlled"],
        )
        existing_pages = self._context.pages
        self.page = existing_pages[0] if existing_pages else self._context.new_page()
        return self.page
