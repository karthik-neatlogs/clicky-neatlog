# Clicky — a voice-driven macOS companion that sees your screen and acts

Clicky lives in the menu bar. Hold **ctrl+option**, speak, and it looks at what you're doing
and either **answers/points** (Clicky-style) or **does the task** — clicking, typing, and
navigating — in your browser, native Mac apps, or any app on screen.

- **Brain:** Google **Gemini** (vision + planning + structured actions)
- **Voice:** **ElevenLabs** — speech-to-text (Scribe) and text-to-speech, one key
- **Web hands:** a **browser extension** that reads the real DOM and clicks real elements
- **Native hands:** macOS **Accessibility API** (AXUIElement)
- **Universal fallback:** **vision** — screenshot + synthetic clicks (works on any app)

> Personal-use build. Keys live in a local `.env`; nothing ships to other users.
>
> 📐 **Full internals** — components, the extension + bridge, data/memory storage, threading,
> and the end-to-end flow — are in **[ARCHITECTURE.md](ARCHITECTURE.md)**.

---

## How it decides what to do (app-aware routing)

Each time you speak, Clicky checks **which app is frontmost** and picks the most precise
method available for it:

| What's in front | Method | Precision |
|---|---|---|
| **A website in Chrome/Brave** (extension connected) | **DOM via the extension** | ✅ exact — real elements, disabled-state aware |
| **A native Mac app** (Finder, System Settings, Mail) | **Accessibility tree** | ✅ exact element positions |
| **An Electron app** (Slack, Cursor, Discord) or anything else | **Vision** (screenshot → coordinates) | ⚠️ approximate |

**Tip for Electron apps:** they expose neither a reachable DOM nor a usable accessibility
tree, so use their **web version** instead (e.g. `app.slack.com` in the browser) — then
Clicky's precise DOM mode handles them like any website.

The web agent is also **smart**, not just reactive:
- **Plans first** — makes a checklist for the task, then follows it (no wandering)
- **Position-aware** — sees each element's place (`@top-right`) to disambiguate look-alikes
- **Playbook memory** — saves what worked per site to `playbooks/<domain>.md`, reads it next time
- **Re-plans** when stuck, **asks you** when unsure, **confirms** destructive actions, **never fabricates** values (emails/names) — it asks you for them

---

## Setup

```bash
# 1. dependencies (into the project venv)
poetry install
poetry run playwright install chromium   # only used for the --own-browser fallback

# 2. keys in .env (this folder)
#    GEMINI_API_KEY=...
#    Elevenlabs_API_Key=...
```

### Load the browser extension (for precise web control)
1. `brave://extensions` (or `chrome://extensions`) → enable **Developer mode**
2. **Load unpacked** → select the `extension/` folder
3. Turn on **"Allow in Incognito"** if you browse there
4. **Reload the extension (↻) and the page whenever `extension/content.js` changes**

### macOS permissions (grant to your terminal, or the app once bundled)
| Permission | For |
|---|---|
| **Microphone** | voice input |
| **Screen Recording** | vision mode screenshots |
| **Input Monitoring** | the ctrl+option / Esc hotkeys |
| **Accessibility** | native-app control + synthetic clicks |

Verify the trickiest one: `poetry run python -c "import Quartz; print(Quartz.CGPreflightListenEventAccess())"` must print `True`.

---

## Run

```bash
# Voice companion (the main way) — hold ctrl+option to talk
poetry run python -m clicky
```

Then: **hold ctrl+option, speak, release.** Examples:
- *"what's on my screen?"* — answers by voice
- *"point at the wifi icon"* — flies the blue cursor there
- *"go to app.neatlogs.com/evals and create a basic human eval"* — drives the web page
- *"open System Settings and turn on Dark Mode"* — drives a native app

**Controls:** hold **ctrl+option** = talk · **Esc** = stop a running task · **Ctrl+C** = quit.
When it asks you a question, **answer the same way** (hold ctrl+option and speak).

---

## What got built (today's work)

- **Menu-bar app** (rumps), no dock icon, permissions UI, **Show Clicky** toggle (transient cursor)
- **Voice loop**: push-to-talk (CGEvent tap) → ElevenLabs STT → … → ElevenLabs TTS, with
  **barge-in** (talking silences Clicky), **noise filtering** (background sounds ignored),
  **push-to-talk answers**, **Esc-stop**, **macOS-voice fallback** on network blips
- **Blue cursor overlay**: transparent always-on-top window, triangle flies on a bezier arc
  to a target with a label bubble; waveform/spinner states
- **Three action backends**: web DOM (extension), native AX, vision — chosen by frontmost app
- **Smart web agent**: planner-executor, position labels, playbook memory, re-click guard
  (don't toggle dropdowns shut), **realistic pointer events** (opens React/Radix dropdowns),
  broad scan (also captures `cursor:pointer` React clickables)

## Project structure

```
clicky/
  menubar.py        # menu-bar app shell + permissions UI + Show-Clicky toggle
  companion.py      # voice loop, app-aware routing (web / native / vision)
  agent.py          # vision see-and-act agent (any app, screenshot + synthetic clicks)
  web_dom_agent.py  # web agent: plan → act on the real DOM via the extension
  browser_bridge.py # local WebSocket server the extension connects to
  playbooks.py      # per-domain markdown memory of learned flows
  overlay.py        # the blue-triangle cursor overlay (bezier flight, states)
  actions.py        # synthetic mouse/keyboard (Quartz) for vision mode
  permissions.py    # mic / screen / input-monitoring / accessibility checks
extension/          # the Clicky Bridge browser extension (manifest + content.js)
playbooks/          # saved <domain>.md recipes (created as it learns)
web_agent/          # shared lower layers (Gemini adapter, schemas, prompts, voice, screen, native)
```

## Known limitations (honest)
- **Electron desktop apps** (Slack/Cursor/Discord): no DOM, empty accessibility tree → vision
  only (imprecise). Use the **web version** for precision.
- **Vision mode** is coordinate-based — it can mis-click small/dense UI and may need a nudge.
- Complex multi-step web flows can still take a wrong turn; it re-plans and asks, but isn't
  infallible (true of all web agents today).
- The animated overlay covers the **primary display** only.
- Heavy narration can hit ElevenLabs rate limits → it falls back to the macOS voice.
