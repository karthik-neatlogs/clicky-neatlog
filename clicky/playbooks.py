"""Playbook memory — what Clicky has learned about how to do things on a given site.

One human-readable markdown file per domain (e.g. playbooks/app.neatlogs.com.md). Before
planning a web task, the agent loads the domain's playbook as a hint; after finishing a task
successfully, it appends what worked. You can read and hand-edit these files.
"""

import re
from pathlib import Path
from urllib.parse import urlparse

_PLAYBOOKS_DIR = Path(__file__).resolve().parent.parent / "playbooks"


def _domain_of(url: str) -> str:
    try:
        host = urlparse(url).hostname or ""
    except Exception:
        host = ""
    # Sanitize for a filename.
    return re.sub(r"[^a-zA-Z0-9.-]", "_", host) or "unknown"


def domain_for(url: str) -> str:
    """Public: the domain a playbook is scoped to (used to label site-specific memory)."""
    return _domain_of(url)


def _playbook_path(url: str) -> Path:
    return _PLAYBOOKS_DIR / f"{_domain_of(url)}.md"


def load_playbook(url: str, max_chars: int = 2500) -> str:
    """Return the saved playbook text for this site, or '' if none yet."""
    path = _playbook_path(url)
    if not path.exists():
        return ""
    text = path.read_text(encoding="utf-8").strip()
    return text[:max_chars]


def save_playbook_entry(url: str, task: str, steps_taken: list[str]) -> None:
    """Append a 'how I did <task>' recipe for this site (best-effort)."""
    if not steps_taken:
        return
    try:
        _PLAYBOOKS_DIR.mkdir(exist_ok=True)
        path = _playbook_path(url)
        lines = [f"## Task: {task}", f"_(on {_domain_of(url)})_", ""]
        for step_number, step in enumerate(steps_taken, start=1):
            lines.append(f"{step_number}. {step}")
        lines.append("")
        entry = "\n".join(lines)
        with path.open("a", encoding="utf-8") as playbook_file:
            playbook_file.write(entry + "\n")
    except Exception as save_error:
        print(f"playbook save failed (non-fatal): {save_error}")
