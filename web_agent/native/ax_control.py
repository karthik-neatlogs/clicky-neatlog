"""Read and act on native macOS app UIs via the Accessibility (AXUIElement) API.

This is the native equivalent of the web layer's perception + actions: we walk the
frontmost app's accessibility tree to list interactive elements, then press/focus/set
them by performing real accessibility actions on the live element objects.

Requires Accessibility permission (System Settings → Privacy & Security → Accessibility)
for whichever process runs Python.
"""

import subprocess

import ApplicationServices as AX
from AppKit import NSWorkspace

# Accessibility roles we treat as actionable/interesting.
_INTERACTIVE_ROLES = {
    "AXButton",
    "AXMenuItem",
    "AXMenuButton",
    "AXPopUpButton",
    "AXCheckBox",
    "AXRadioButton",
    "AXTextField",
    "AXTextArea",
    "AXSearchField",
    "AXComboBox",
    "AXLink",
    "AXSlider",
    "AXTab",
    "AXDisclosureTriangle",
}

# Some constants vary by macOS/pyobjc; resolve defensively with string fallbacks.
_ROLE_ATTR = getattr(AX, "kAXRoleAttribute", "AXRole")
_TITLE_ATTR = getattr(AX, "kAXTitleAttribute", "AXTitle")
_VALUE_ATTR = getattr(AX, "kAXValueAttribute", "AXValue")
_DESCRIPTION_ATTR = getattr(AX, "kAXDescriptionAttribute", "AXDescription")
_CHILDREN_ATTR = getattr(AX, "kAXChildrenAttribute", "AXChildren")
_FOCUSED_ATTR = getattr(AX, "kAXFocusedAttribute", "AXFocused")
_PRESS_ACTION = getattr(AX, "kAXPressAction", "AXPress")


def is_accessibility_trusted() -> bool:
    """Whether this process is allowed to use the Accessibility API."""
    return bool(AX.AXIsProcessTrusted())


def frontmost_app_element():
    """Return (app_ax_element, app_name) for the frontmost application, or (None, None)."""
    frontmost_application = NSWorkspace.sharedWorkspace().frontmostApplication()
    if frontmost_application is None:
        return None, None
    process_id = frontmost_application.processIdentifier()
    app_element = AX.AXUIElementCreateApplication(process_id)
    return app_element, frontmost_application.localizedName()


def _copy_attribute(element, attribute):
    """Read one accessibility attribute, returning None on any error."""
    error_code, value = AX.AXUIElementCopyAttributeValue(element, attribute, None)
    if error_code != 0:
        return None
    return value


def collect_interactive_elements(root_element, max_elements: int = 120):
    """Walk the accessibility tree and return (elements_metadata, id_to_axelement_map).

    elements_metadata is a list of {id, role, name}; the map lets the action layer act
    on the live AXUIElement for a chosen id.
    """
    collected_metadata: list[dict] = []
    id_to_element: dict = {}
    next_index = 0

    def walk(element, depth: int) -> None:
        nonlocal next_index
        if len(collected_metadata) >= max_elements or depth > 18:
            return

        role = _copy_attribute(element, _ROLE_ATTR) or ""
        if role in _INTERACTIVE_ROLES:
            title = _copy_attribute(element, _TITLE_ATTR) or ""
            value = _copy_attribute(element, _VALUE_ATTR)
            description = _copy_attribute(element, _DESCRIPTION_ATTR) or ""
            visible_name = (title or (str(value) if value else "") or description).strip()

            element_id = f"a{next_index}"
            next_index += 1
            collected_metadata.append(
                {"id": element_id, "role": role, "name": visible_name[:100]}
            )
            id_to_element[element_id] = element

        children = _copy_attribute(element, _CHILDREN_ATTR) or []
        for child in children:
            walk(child, depth + 1)

    walk(root_element, 0)
    return collected_metadata, id_to_element


_POSITION_ATTR = getattr(AX, "kAXPositionAttribute", "AXPosition")
_SIZE_ATTR = getattr(AX, "kAXSizeAttribute", "AXSize")
# AXValue wrapper type codes: 1 = CGPoint, 2 = CGSize.
_AX_VALUE_CGPOINT = 1
_AX_VALUE_CGSIZE = 2


def _element_center(element):
    """Return an element's center as a global screen point (top-left origin), or None."""
    position_value = _copy_attribute(element, _POSITION_ATTR)
    size_value = _copy_attribute(element, _SIZE_ATTR)
    if position_value is None or size_value is None:
        return None
    position_ok, point = AX.AXValueGetValue(position_value, _AX_VALUE_CGPOINT, None)
    size_ok, size = AX.AXValueGetValue(size_value, _AX_VALUE_CGSIZE, None)
    if not (position_ok and size_ok):
        return None
    return (float(point.x) + float(size.width) / 2.0, float(point.y) + float(size.height) / 2.0)


def collect_clickable_elements_with_positions(root_element, max_elements: int = 150):
    """Walk the AX tree and return (metadata, id->element map) for named, positioned controls.

    Each metadata entry is {id, role, name, center} where center is a global screen point —
    so we can click the REAL element precisely instead of guessing pixels from a screenshot.
    """
    collected_metadata: list[dict] = []
    id_to_element: dict = {}
    next_index = 0

    def walk(element, depth: int) -> None:
        nonlocal next_index
        if len(collected_metadata) >= max_elements or depth > 24:
            return

        role = _copy_attribute(element, _ROLE_ATTR) or ""
        if role in _INTERACTIVE_ROLES:
            title = _copy_attribute(element, _TITLE_ATTR) or ""
            value = _copy_attribute(element, _VALUE_ATTR)
            description = _copy_attribute(element, _DESCRIPTION_ATTR) or ""
            name = (title or (str(value) if value else "") or description).strip()
            center = _element_center(element)
            if name and center is not None:
                element_id = f"a{next_index}"
                next_index += 1
                collected_metadata.append(
                    {"id": element_id, "role": role, "name": name[:80], "center": center}
                )
                id_to_element[element_id] = element

        children = _copy_attribute(element, _CHILDREN_ATTR) or []
        for child in children:
            walk(child, depth + 1)

    walk(root_element, 0)
    return collected_metadata, id_to_element


def press_element(element) -> bool:
    """Perform the accessibility press action (the real 'click')."""
    return AX.AXUIElementPerformAction(element, _PRESS_ACTION) == 0


def focus_element(element) -> bool:
    """Give keyboard focus to an element."""
    return AX.AXUIElementSetAttributeValue(element, _FOCUSED_ATTR, True) == 0


def set_element_value(element, text: str) -> bool:
    """Set a text element's value (type/replace its contents)."""
    return AX.AXUIElementSetAttributeValue(element, _VALUE_ATTR, text) == 0


def open_application(app_name: str) -> None:
    """Launch (or bring to front) a macOS application by name."""
    subprocess.run(["open", "-a", app_name], check=False)
