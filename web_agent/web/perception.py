"""Page perception: turn the live DOM into a compact list of interactive elements.

We inject a small JS function that finds visible, interactive elements, tags each one
with a stable ``data-agent-id`` attribute, and returns its descriptive metadata. The
agent later acts on an element by selecting it via that same attribute — far more
reliable than guessing pixel coordinates.

This is the "set of marks" approach common to modern web agents.
"""

from playwright.sync_api import Page

# JS that runs in the page. It labels interactive elements and returns their metadata.
_COLLECT_INTERACTIVE_ELEMENTS_JS = r"""
() => {
  const interactiveSelector = [
    'a[href]', 'button', 'input', 'textarea', 'select',
    '[role=button]', '[role=link]', '[role=tab]', '[role=menuitem]',
    '[role=checkbox]', '[role=radio]', '[role=switch]', '[role=combobox]',
    '[contenteditable=""]', '[contenteditable=true]', '[onclick]'
  ].join(', ');

  const candidateElements = Array.from(document.querySelectorAll(interactiveSelector));
  const collectedElements = [];
  let nextIndex = 0;

  for (const element of candidateElements) {
    const boundingRect = element.getBoundingClientRect();
    if (boundingRect.width === 0 || boundingRect.height === 0) continue;

    const computedStyle = window.getComputedStyle(element);
    if (computedStyle.visibility === 'hidden' ||
        computedStyle.display === 'none' ||
        computedStyle.opacity === '0') continue;

    const elementId = 'e' + (nextIndex++);
    element.setAttribute('data-agent-id', elementId);

    const visibleName = (
      element.innerText ||
      element.value ||
      element.getAttribute('aria-label') ||
      element.getAttribute('placeholder') ||
      element.getAttribute('title') ||
      element.getAttribute('alt') ||
      ''
    ).trim().replace(/\s+/g, ' ').slice(0, 120);

    const tagLower = element.tagName.toLowerCase();
    const isDisabled = element.disabled === true ||
      element.getAttribute('aria-disabled') === 'true';
    // Current value of form fields, so the agent knows what is still empty.
    let currentValue = '';
    if (tagLower === 'input' || tagLower === 'textarea' || tagLower === 'select') {
      currentValue = (element.value || '').toString().trim().slice(0, 60);
    }
    const isRequired = element.required === true ||
      element.getAttribute('aria-required') === 'true';

    collectedElements.push({
      id: elementId,
      tag: tagLower,
      role: element.getAttribute('role') || '',
      type: element.getAttribute('type') || '',
      name: visibleName,
      placeholder: element.getAttribute('placeholder') || '',
      href: element.getAttribute('href') || '',
      disabled: isDisabled,
      value: currentValue,
      required: isRequired,
    });
  }

  // Visible page text, so the agent can READ content (not just act on controls).
  const visibleText = document.body
    ? document.body.innerText.replace(/\s+\n/g, '\n').replace(/\n{3,}/g, '\n\n').trim()
    : '';

  return {
    url: window.location.href,
    title: document.title,
    scrollY: window.scrollY,
    scrollHeight: document.body ? document.body.scrollHeight : 0,
    innerHeight: window.innerHeight,
    elements: collectedElements,
    visibleText: visibleText,
  };
}
"""

# How much visible page text to show the model (characters). Keeps payloads reasonable.
_MAX_VISIBLE_TEXT_CHARS = 3500


def snapshot_page(page: Page) -> dict:
    """Return a dict with the current url, title, scroll info, and interactive elements.

    Side effect: tags the live DOM elements with ``data-agent-id`` so the action layer
    can locate them.
    """
    return page.evaluate(_COLLECT_INTERACTIVE_ELEMENTS_JS)


def format_elements_for_model(elements: list[dict]) -> str:
    """Render the element list as compact text lines the model can read."""
    if not elements:
        return "(no interactive elements found)"

    lines: list[str] = []
    for element in elements:
        descriptor_parts = [f"[{element['id']}]", f"<{element['tag']}>"]
        if element["role"]:
            descriptor_parts.append(f"role={element['role']}")
        if element["type"]:
            descriptor_parts.append(f"type={element['type']}")
        if element["name"]:
            descriptor_parts.append(f'"{element["name"]}"')
        elif element["placeholder"]:
            descriptor_parts.append(f'placeholder="{element["placeholder"]}"')

        # Form-field state: show the current value, or mark it empty (and required).
        if element["tag"] in ("input", "textarea", "select"):
            current_value = element.get("value", "")
            if current_value:
                descriptor_parts.append(f'value="{current_value}"')
            else:
                descriptor_parts.append("(empty)")
            if element.get("required"):
                descriptor_parts.append("(required)")

        # Disabled controls cannot be clicked yet.
        if element.get("disabled"):
            descriptor_parts.append("[DISABLED]")

        if element["href"]:
            descriptor_parts.append(f"href={element['href'][:80]}")
        lines.append(" ".join(descriptor_parts))
    return "\n".join(lines)


def visible_text_for_model(page_snapshot: dict) -> str:
    """Return the page's visible text, truncated to a model-friendly length."""
    text = page_snapshot.get("visibleText", "") or ""
    if len(text) > _MAX_VISIBLE_TEXT_CHARS:
        return text[:_MAX_VISIBLE_TEXT_CHARS] + "\n…(text truncated)…"
    return text


def name_for_element_id(elements: list[dict], element_id: str | None) -> str:
    """Look up the visible name of an element by id (for logging/safety messages)."""
    if not element_id:
        return ""
    for element in elements:
        if element["id"] == element_id:
            return element["name"] or element["placeholder"] or element["tag"]
    return ""
