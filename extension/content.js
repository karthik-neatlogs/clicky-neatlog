// Clicky Bridge — content script.
//
// Connects to Clicky's local WebSocket server and lets it SEE and ACT on the current page:
//   - scan: return interactive elements (text, role, exact box, disabled/empty state)
//   - click / type / scroll / navigate: act directly on the real DOM element
//
// Clicking the real DOM element (el.click()) is pixel-exact and overlay-proof — the whole
// point of going through the page instead of guessing coordinates from a screenshot.

(function () {
  const WS_URL = "ws://localhost:8765";
  let socket = null;

  function connect() {
    try {
      socket = new WebSocket(WS_URL);
    } catch (e) {
      setTimeout(connect, 2000);
      return;
    }
    socket.onopen = register;
    socket.onmessage = (event) => handleCommand(JSON.parse(event.data));
    socket.onclose = () => setTimeout(connect, 2000);
    socket.onerror = () => {};
  }

  function register() {
    if (socket && socket.readyState === 1) {
      socket.send(
        JSON.stringify({ type: "register", url: location.href, visible: !document.hidden })
      );
    }
  }
  document.addEventListener("visibilitychange", register);

  function handleCommand(message) {
    if (message.type !== "command") return;
    let result = null;
    try {
      if (message.command === "scan") result = scanPage();
      else if (message.command === "click") result = clickElement(message.id);
      else if (message.command === "type") result = typeIntoElement(message.id, message.text);
      else if (message.command === "scroll") result = scrollPage(message.direction);
      else if (message.command === "navigate") result = navigate(message.url);
    } catch (error) {
      result = { ok: false, error: String(error) };
    }
    if (socket && socket.readyState === 1) {
      socket.send(JSON.stringify({ type: "response", request_id: message.request_id, result }));
    }
  }

  function elementById(clickyId) {
    return document.querySelector('[data-clicky-id="' + clickyId + '"]');
  }

  function scanPage() {
    const elements = [];
    const chromeOffset = window.outerHeight - window.innerHeight; // ≈ browser toolbar height
    const counter = { value: 0 };
    const MAX_ELEMENTS = 350;

    // Clear ids from the previous scan so this scan re-labels from scratch.
    document.querySelectorAll("[data-clicky-id]").forEach((el) =>
      el.removeAttribute("data-clicky-id")
    );

    function consider(element) {
      if (elements.length >= MAX_ELEMENTS) return;
      if (element.hasAttribute("data-clicky-id")) return; // already added this scan
      const rect = element.getBoundingClientRect();
      if (rect.width === 0 || rect.height === 0) return;
      if (rect.bottom < 0 || rect.top > window.innerHeight) return;
      if (rect.right < 0 || rect.left > window.innerWidth) return;
      const style = window.getComputedStyle(element);
      if (style.visibility === "hidden" || style.display === "none" || style.opacity === "0")
        return;

      const clickyId = "e" + counter.value++;
      element.setAttribute("data-clicky-id", clickyId);
      const tag = element.tagName.toLowerCase();
      const name = (
        element.innerText ||
        element.value ||
        element.getAttribute("aria-label") ||
        element.getAttribute("placeholder") ||
        element.getAttribute("title") ||
        ""
      ).trim().replace(/\s+/g, " ").slice(0, 100);

      elements.push({
        id: clickyId,
        tag: tag,
        role: element.getAttribute("role") || "",
        type: element.getAttribute("type") || "",
        name: name,
        placeholder: element.getAttribute("placeholder") || "",
        href: element.getAttribute("href") || "",
        value: tag === "input" || tag === "textarea" ? (element.value || "").slice(0, 60) : "",
        disabled: element.disabled === true || element.getAttribute("aria-disabled") === "true",
        required: element.required === true || element.getAttribute("aria-required") === "true",
        screen_x: window.screenX + rect.left + rect.width / 2,
        screen_y: window.screenY + chromeOffset + rect.top + rect.height / 2,
        xr: +((rect.left + rect.width / 2) / window.innerWidth).toFixed(2),
        yr: +((rect.top + rect.height / 2) / window.innerHeight).toFixed(2),
      });
    }

    // Decide if an element is something the agent could click.
    const INTERACTIVE_TAGS = new Set(["A", "BUTTON", "INPUT", "TEXTAREA", "SELECT"]);
    const INTERACTIVE_ROLES = new Set([
      "button", "link", "tab", "menuitem", "menuitemradio", "option",
      "checkbox", "radio", "switch", "combobox",
    ]);

    function isInteractive(element) {
      if (INTERACTIVE_TAGS.has(element.tagName)) return true;
      const role = element.getAttribute && element.getAttribute("role");
      if (role && INTERACTIVE_ROLES.has(role)) return true;
      if (element.hasAttribute && (element.hasAttribute("onclick") ||
          element.hasAttribute("contenteditable") || element.hasAttribute("tabindex"))) {
        return true;
      }
      // React/custom clickables: cursor:pointer + short text (no standard attribute).
      const text = (element.innerText || "").trim();
      if (!text || text.length > 60) return false;
      try {
        return window.getComputedStyle(element).cursor === "pointer";
      } catch (e) {
        return false;
      }
    }

    // Recursive walk that ALSO descends into open shadow roots — a flat querySelectorAll
    // never sees shadow-DOM content (where many React dropdowns/menus live). This is what
    // was hiding 'Human Eval'.
    function walk(node) {
      const children = node.children || [];
      for (const element of children) {
        if (elements.length >= MAX_ELEMENTS) return;
        if (isInteractive(element)) consider(element);
        if (element.shadowRoot) walk(element.shadowRoot); // pierce shadow DOM
        walk(element);
      }
    }
    walk(document.body);

    return {
      url: location.href,
      title: document.title,
      scrollY: window.scrollY,
      scrollHeight: document.body ? document.body.scrollHeight : 0,
      innerHeight: window.innerHeight,
      visibleText: (document.body ? document.body.innerText : "").trim().slice(0, 3000),
      elements: elements,
    };
  }

  function clickElement(clickyId) {
    const element = elementById(clickyId);
    if (!element) return { ok: false, error: "element not found" };
    element.scrollIntoView({ block: "center", inline: "center" });

    const rect = element.getBoundingClientRect();
    const clientX = rect.left + rect.width / 2;
    const clientY = rect.top + rect.height / 2;
    // `composed: true` lets events cross shadow-DOM boundaries; button/buttons make
    // pointerdown look like a real left-click (Radix checks event.button === 0).
    const move = { bubbles: true, cancelable: true, composed: true, view: window, clientX, clientY, button: 0, buttons: 0 };
    const down = { ...move, buttons: 1 };
    const ptrDown = { ...down, pointerId: 1, pointerType: "mouse", isPrimary: true };
    const ptrUpOver = { ...move, pointerId: 1, pointerType: "mouse", isPrimary: true };

    // Radix/Headless dropdown triggers OPEN on pointerdown — and a trailing click() would
    // toggle them shut again. Detect such triggers and skip the closing click.
    const isPopupTrigger = !!(
      element.getAttribute("aria-haspopup") ||
      element.getAttribute("aria-expanded") ||
      (element.closest && element.closest("[aria-haspopup],[aria-expanded]"))
    );

    try {
      element.dispatchEvent(new PointerEvent("pointerover", ptrUpOver));
      element.dispatchEvent(new PointerEvent("pointerdown", ptrDown));
      element.dispatchEvent(new MouseEvent("mousedown", down));
      element.dispatchEvent(new PointerEvent("pointerup", ptrUpOver));
      element.dispatchEvent(new MouseEvent("mouseup", move));
    } catch (eventError) {
      // PointerEvent unavailable in some contexts — fall through to native click.
    }

    if (isPopupTrigger) {
      // pointerdown already opened the menu; don't click (that would close it).
      return { ok: true, popup: true };
    }
    element.click(); // normal buttons/links respond to the click event
    return { ok: true };
  }

  function typeIntoElement(clickyId, text) {
    const element = elementById(clickyId);
    if (!element) return { ok: false, error: "element not found" };
    element.focus();

    // Contenteditable / rich-text editors (ProseMirror, Slate, Lexical, etc.) have no
    // `.value` — setting it does nothing. Write the text and fire beforeinput/input so the
    // editor's React state registers it.
    const isContentEditable =
      element.isContentEditable || element.getAttribute("contenteditable") === "true";
    if (isContentEditable) {
      element.textContent = text;
      try {
        const range = document.createRange();
        range.selectNodeContents(element);
        range.collapse(false); // caret at end
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
      } catch (caretError) {
        // selection APIs can throw in detached nodes — the text is already set, continue.
      }
      element.dispatchEvent(
        new InputEvent("beforeinput", { bubbles: true, cancelable: true, inputType: "insertText", data: text })
      );
      element.dispatchEvent(
        new InputEvent("input", { bubbles: true, inputType: "insertText", data: text })
      );
      element.dispatchEvent(new Event("change", { bubbles: true }));
      return { ok: true, contenteditable: true };
    }

    // Standard <input>/<textarea>: use the native setter so React's onChange fires.
    const prototype =
      element.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const valueSetter = Object.getOwnPropertyDescriptor(prototype, "value");
    if (valueSetter && valueSetter.set) valueSetter.set.call(element, text);
    else element.value = text;
    element.dispatchEvent(new Event("input", { bubbles: true }));
    element.dispatchEvent(new Event("change", { bubbles: true }));
    return { ok: true };
  }

  function scrollPage(direction) {
    window.scrollBy(0, direction === "up" ? -450 : 450);
    return { ok: true };
  }

  function navigate(url) {
    location.href = url;
    return { ok: true };
  }

  connect();
})();
