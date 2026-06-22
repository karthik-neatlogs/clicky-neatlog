# Clicky — Architecture (end to end)

This document explains how Clicky works internally: the components, the full data flow for
one spoken command, how the browser extension + bridge let it control web pages, the three
action backends, where data/memory is stored, the threading model, and coordinate mapping.

---

## 1. The big picture

```
                                  ┌──────────────────────────────────────────────┐
   you ── ctrl+option ──▶         │            CLICKY (one Python process)        │
   (speak)                        │                                              │
                                  │  MAIN THREAD (rumps / AppKit run loop)        │
                                  │   • menu-bar app (menubar.py)                 │
                                  │   • push-to-talk CGEvent tap  (hotkey)        │
                                  │   • blue-cursor overlay  (overlay.py, 60fps)  │
                                  │                                              │
                                  │  WORKER THREAD (companion.py)                 │
   mic ──────────────────────────▶   record → STT → ROUTER → agent → TTS         │
   speakers ◀──────────────────────  (one utterance at a time)                   │
                                  │                                              │
                                  │  BRIDGE THREAD (browser_bridge.py)            │
                                  │   • asyncio WebSocket server :8765            │
                                  └───────────────┬──────────────┬───────────────┘
                                                  │              │
        ┌─────────────────────────────────────────┘              │
        ▼ (web tasks)                                             ▼ (native / vision tasks)
  BROWSER EXTENSION  ◀── ws://localhost:8765 ──▶            macOS APIs
  (content.js in your Chrome/Brave)                          • Accessibility (AXUIElement)
   • scan the DOM                                            • Quartz CGEvent (synthetic click)
   • click/type real elements                               • ScreenCaptureKit / mss (screenshot)

        ┌──────────────── external services (via the proxy-less .env keys) ───────────────┐
        │  Google Gemini  (vision + planning + structured actions)                         │
        │  ElevenLabs     (Scribe speech-to-text  +  text-to-speech)                       │
        └──────────────────────────────────────────────────────────────────────────────┘

        Memory on disk:  .env (keys)   ·   playbooks/<domain>.md (learned web recipes)
```

The single most important design idea: **Clicky picks the most precise "hands" available
for whatever app is in front** — DOM for websites, Accessibility for native apps, vision for
everything else.

---

## 2. End-to-end flow for one spoken command

1. **Trigger.** You hold **ctrl+option**. A *listen-only Quartz CGEvent tap*
   (`web_agent/voice/hotkey.py`) on the main run loop detects the modifier chord and fires
   `on_press`. That immediately: **stops any TTS** (barge-in, so Clicky never talks over you),
   **signals any running task to stop** (`safety.guards.request_stop`), and **starts the mic**
   (`web_agent/voice/recorder.py`, sounddevice).

2. **Capture.** You speak; on release, `on_release` stops the recorder and gets a WAV.
   - If Clicky was **awaiting an answer** to a question, this audio goes to the *answer queue*.
   - Otherwise it goes to the *task queue*.

3. **Transcribe.** The **worker thread** pulls the audio → **ElevenLabs Scribe** STT
   (`web_agent/voice/stt.py`, language forced to English, tiny clips/errors ignored) →
   a **noise filter** (`companion._meaningful_speech`) drops background-noise transcripts
   like `(music)` / `(footsteps)`.

4. **Route.** `companion._handle_utterance` checks the **frontmost app**:
   - **Browser frontmost + a tab connected** → `WebDomAgent` (precise DOM).
   - **Anything else** → `ClickyActionAgent` (vision).

5. **Act** (the agent loop — see §5/§6).

6. **Speak.** Narration and the final answer go to **ElevenLabs TTS**
   (`web_agent/voice/tts.py`, played with `afplay`); if the network blips it falls back to the
   macOS `say` voice. The **blue triangle overlay** flies to anything it points at/clicks.

Threading keeps the UI responsive: hotkey + overlay on the **main thread**, the blocking work
(STT/Gemini/TTS/clicks) on a **single worker thread**, and the WebSocket server on its **own
asyncio thread**.

---

## 3. The browser extension — how it helps and works

A website's DOM lives inside the browser's sandbox. The OS can't read it, and a screenshot is
imprecise. The **extension is a content script that runs *inside* the page**, so it can read
the real DOM and click real elements. This is what makes web control exact.

**Files:** `extension/manifest.json` (MV3, `<all_urls>`) and `extension/content.js`.

**What the content script does:**
- **Connects** to Clicky's local server at `ws://localhost:8765` (localhost is exempt from
  mixed-content blocking, so this works even from https pages) and **registers** its
  `url` + `visible` (`!document.hidden`), updating on `visibilitychange`.
- **`scan`** — builds the element list Clicky reasons over by **recursively walking the DOM
  tree and piercing open shadow roots** (a flat `document.querySelectorAll` is blind to
  shadow DOM, where many component libraries render menus). An element counts as interactive
  if it's a standard control (`button`/`a`/`input`/`[role=…]`/`[onclick]`/`[tabindex]`) **or**
  has `cursor: pointer` + short text (React/Radix items like "Human Eval" that have no standard
  attribute). Each element reports: `id`, tag, role, **name** (text), `value`, `disabled`,
  `required`, **viewport position** (`xr`/`yr`, 0..1 → "top-right" etc.), and an approximate
  screen point. (Finding "Human Eval" required *both* the shadow-pierce and the cursor:pointer
  rule — it's a Radix menu item with neither a `role` nor an `href`.)
- **`click`** — dispatches a **realistic pointer+mouse sequence**
  (`pointerover → pointerdown → mousedown → pointerup → mouseup`) with proper `button`/`buttons`
  state and `composed: true` (so it crosses shadow boundaries) — *not* just `element.click()`.
  Two reasons: (1) many React dropdowns (Radix/Headless) open on **`pointerdown`**, which
  `element.click()` never fires; (2) those triggers **close again on a trailing click** — so
  for a **popup trigger** (detected via `aria-haspopup`/`aria-expanded`) we fire pointerdown to
  open it and **deliberately skip the click**, leaving the menu open. Normal buttons/links still
  get a real `element.click()`.
- **`type`** — sets the value via the native setter and dispatches `input`/`change` (so
  React registers it). **`scroll`** / **`navigate`** as named.

Because clicking acts on the **DOM node itself**, it's overlay-proof and pixel-exact — no
coordinate guessing. (The screen point is only used to fly the cosmetic blue triangle there.)

> Reload the extension (and the page) whenever `content.js` changes — Chrome only re-reads it
> on reload.

---

## 4. The bridge — connecting Clicky to the extension

`clicky/browser_bridge.py` is a **WebSocket server** (the `websockets` library) running on its
**own asyncio thread**, so it never blocks the menu-bar loop or the worker.

**Protocol (JSON):**
- extension → bridge: `{type:"register"/"visibility", url, visible}` and
  `{type:"response", request_id, result}`
- bridge → extension: `{type:"command", request_id, command, ...params}`

**Active-tab selection.** Multiple tabs can connect; the bridge sends commands to the
**visible** one (falls back to any). So a command lands on the tab you're actually viewing.

**Sync API over an async server.** The worker thread calls plain methods —
`bridge.scan()`, `.click(id)`, `.type_text(id, text)`, `.scroll(dir)`, `.navigate(url)`.
Internally `_call` assigns a `request_id`, schedules the WebSocket send on the asyncio loop
via `run_coroutine_threadsafe`, and **blocks on a `concurrent.futures.Future`** until the
matching `response` arrives (or a timeout). It binds with a **retry** so restarts don't fail
on a still-held port, and `has_active_tab()` gates web mode.

---

## 5. The three action backends

| Backend | File | How it acts | Used when |
|---|---|---|---|
| **Web (DOM)** | `web_dom_agent.py` + extension + bridge | scan DOM → click the real element | a website is frontmost |
| **Native (AX)** | `web_agent/native/` | read the app's Accessibility tree → `AXUIElementPerformAction` | a native Mac app is frontmost |
| **Vision** | `agent.py` + `actions.py` | screenshot → Gemini returns coordinates → synthetic `CGEvent` click | anything else (Electron, etc.) |

All three share the same brain (`web_agent/brain/model.py`, Gemini), the voice-ask
human-in-the-loop, and the safety gate.

---

## 6. The smart web agent (why it doesn't wander)

`WebDomAgent` is **plan-then-execute**, not pure react:
1. **Plan** — `make_web_plan` produces a checklist from the live page + the site's playbook.
2. **Execute** — each step it `scan`s, builds state (goal + **plan** + position-labeled
   elements + visible text + history), and asks Gemini for **one** `WebAction`
   (`click/type/scroll/navigate/done/ask_user`). It follows the plan in order.
3. **Guards**: a **re-click guard** (clicking the same element twice toggles a dropdown shut,
   so it's blocked and nudged to pick the revealed item); **re-plan once** when stuck, then
   **ask you**; **confirm** destructive actions; **never fabricate** values (asks instead).
4. **Position awareness** disambiguates look-alikes ("+ Eval @top-right" vs "Eval" tab).

The vision agent (`ClickyActionAgent`) is the same shape but perceives via screenshot and
acts via synthetic clicks/keys.

---

## 7. Where data & memory are stored

| Data | Location | Lifetime |
|---|---|---|
| **API keys** | `.env` (`GEMINI_API_KEY`, `Elevenlabs_API_Key`) | persistent, local only |
| **Playbooks** (learned web recipes) | `playbooks/<domain>.md`, one markdown file per site | persistent; appended on each successful web task, read before planning |
| **Per-task history / plan** | in memory inside the agent loop | the current task only (not persisted across utterances) |
| **Settings/overrides** | env vars (model, voice, port, profile dirs, answer window) | per-run |
| **Browser session/logins** | your own browser profile (the extension runs in *your* Brave/Chrome) | managed by your browser |
| **Extension state** | none — the content script is stateless per page | n/a |

**Playbook memory** is the durable "learning": after Clicky finishes a web task it appends a
`## Task: …` recipe (the step names, e.g. "click + Eval (top-right) → choose Human Eval → …")
to `playbooks/<domain>.md`. Files are **per domain** (`app.neatlogs.com.md`), so one site's
recipes never leak to another, and they're plain markdown you can read and edit. Before
planning, the agent loads that file and the planner is told it applies **only to that site**.

---

## 8. Threading model

- **Main thread** — rumps `NSApplication` run loop: the menu bar, the overlay's 60fps
  `rumps.Timer`, the push-to-talk CGEvent tap (attached to this run loop), and the status timer.
- **Worker thread** (`companion._worker_loop`) — consumes the audio queue and runs the agent
  (STT → Gemini → clicks → TTS are all blocking; kept off the main thread).
- **Bridge thread** — the asyncio WebSocket server.
- **sounddevice audio thread** — the mic callback (just buffers frames).
- **afplay subprocess** — TTS playback (interruptible for barge-in).

Cross-thread state is passed safely: the worker reports status into a variable the main-thread
timer reads; the bridge marshals via `run_coroutine_threadsafe`; overlay commands are simple
attribute writes the main-thread tick consumes.

---

## 9. Coordinate systems

- **Vision mode**: a screenshot is captured (`mss`) at the display's pixel size; Gemini returns
  pixel coordinates; `screen/pointing.py` maps **pixels → screen points** using Quartz
  `CGDisplayBounds` (Retina-safe), then posts a `CGEvent` click there.
- **Web mode**: **no coordinates are needed to click** — the extension clicks the DOM node
  directly. The element's approximate **screen point** (`window.screenX + chromeOffset +
  rect`) is sent only so the blue triangle can fly there as visual feedback.
- **Overlay**: Quartz points are **top-left origin**; AppKit windows are **bottom-left** — the
  overlay flips Y (`primary_height - y`) and floats above all apps via an *accessory* activation
  policy + a high window level + periodic re-assert.

---

## 10. Security

No API keys ship anywhere shared — they live only in the local `.env`. (For a multi-user build
the keys would move behind a proxy, but this is a personal, single-machine app.) The extension
talks only to `localhost`; the bridge accepts only local connections.
