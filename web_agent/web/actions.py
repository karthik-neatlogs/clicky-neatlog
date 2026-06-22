"""Execute a single WebAction against the live page via Playwright."""

from playwright.sync_api import Page

from ..brain.schemas import WebAction


def execute_web_action(page: Page, action: WebAction) -> None:
    """Perform the action. Raises on failure so the loop can record and recover."""
    kind = action.action

    if kind == "navigate":
        url = (action.text or "").strip()
        if not url:
            raise ValueError("navigate requires a URL in 'text'")
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        page.goto(url, wait_until="domcontentloaded", timeout=20000)

    elif kind == "scroll":
        page.mouse.wheel(0, 700)
        page.wait_for_timeout(400)

    elif kind == "wait":
        page.wait_for_timeout(1200)

    elif kind in ("click", "type"):
        if not action.target_id:
            raise ValueError(f"{kind} requires a target_id")
        locator = page.locator(f'[data-agent-id="{action.target_id}"]')
        # Best-effort pre-scroll. click()/fill() auto-scroll and auto-wait anyway, so a
        # timeout here (e.g. an element behind an autocomplete dropdown) must not abort.
        try:
            locator.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass

        if kind == "click":
            locator.click(timeout=6000)
        else:  # type
            text_to_type = action.text or ""
            try:
                # fill() clears then types — works for inputs/textareas.
                locator.fill(text_to_type, timeout=4000)
            except Exception:
                # Fallback for contenteditable / custom widgets: focus then type.
                locator.click(timeout=4000)
                page.keyboard.type(text_to_type)

    else:
        raise ValueError(f"Action '{kind}' is not executable here")

    # Let the page settle after the action; ignore timeouts on slow/streaming pages.
    try:
        page.wait_for_load_state("domcontentloaded", timeout=6000)
    except Exception:
        pass
