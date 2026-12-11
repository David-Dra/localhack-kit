"""prefs: what the user told Homebase they prefer (appointment hours, working days, language, reply tone), remembered.

One plain file, sandbox/preferences.yaml (key: value), that the user can read and edit. Nothing is guessed: a
preference exists only after set_preference saved it, get_preferences shows every one and which tool uses it, and
forget_preference removes it. The calendar and language skills read it through load() (loaded by file path).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

GROUP = "prefs"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
FILE = "preferences.yaml"
TONES = ("polite", "firm", "short", "formal")
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
MAX_VALUE = 200

# key -> (what the value looks like, what uses it)
KNOWN = {
    "appointment_hours": ("HH:MM-HH:MM, e.g. 09:00-12:00", "find_free_slots and book_appointment search only then"),
    "working_days": ("days, e.g. mon-fri or mon,tue,thu", "find_free_slots and book_appointment use only these days"),
    "quiet_hours": ("HH:MM-HH:MM, e.g. 20:00-08:00", "find_free_slots and book_appointment never offer these hours"),
    "language": ("a language, e.g. English or German", "the language replies and drafts are written in"),
    "reply_tone": ("polite, firm, short or formal", "rewrite uses it when no tone is given"),
}
_HOURS = re.compile(r"^(\d{1,2}):([0-5]\d)\s*-\s*(\d{1,2}):([0-5]\d)$")
_KEY = re.compile(r"^[a-z][a-z0-9_]{0,39}$")


def hours(value: str) -> tuple[str, str]:
    """'9:00-12:00' -> ('09:00', '12:00'). Raises ValueError for anything else."""
    m = _HOURS.match(str(value).strip())
    if not m or int(m.group(1)) > 23 or int(m.group(3)) > 23:
        raise ValueError(f"hours must look like 09:00-12:00, got '{value}'")
    a, b = f"{int(m.group(1)):02d}:{m.group(2)}", f"{int(m.group(3)):02d}:{m.group(4)}"
    if a == b:
        raise ValueError(f"'{value}' is an empty range")
    return a, b


def days(value: str) -> list[int]:
    """'mon-fri' / 'mon,wed,fri' / 'Monday Tuesday' -> weekday numbers (Monday = 0). Raises ValueError."""
    out: list[int] = []
    text = re.sub(r"\s*-\s*", "-", str(value).strip().lower())
    for part in re.split(r"[,\s;/]+|\band\b", text):
        if not part:
            continue
        ends = [x.strip()[:3] for x in part.split("-")]
        if len(ends) > 2 or any(e not in DAYS for e in ends):
            raise ValueError(f"working_days must name days like mon-fri or mon,tue,thu, got '{value}'")
        a, b = DAYS.index(ends[0]), DAYS.index(ends[-1])
        span = range(a, b + 1) if a <= b else [*range(a, 7), *range(0, b + 1)]
        out += [d for d in span if d not in out]
    if not out:
        raise ValueError("working_days is empty")
    return sorted(out)


def _normalize(key: str, value: str) -> str:
    if key in ("appointment_hours", "quiet_hours"):
        return "-".join(hours(value))
    if key == "working_days":
        return ",".join(DAYS[d] for d in days(value))
    if key == "reply_tone":
        tone = value.lower()
        if tone not in TONES:
            raise ValueError(f"reply_tone must be one of {', '.join(TONES)}")
        return tone
    return value


def _path(sandbox: Path | None = None) -> Path:
    return Path(sandbox or SANDBOX) / FILE


def load(sandbox: Path | None = None) -> dict[str, str]:
    """Every saved preference ({} when there is no file or it is unreadable)."""
    try:
        data = yaml.safe_load(_path(sandbox).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if v is not None}


def _save(prefs: dict[str, str]) -> None:
    p = _path()
    p.parent.mkdir(parents=True, exist_ok=True)
    head = "# Homebase preferences: what the user said they prefer. Edit or delete freely.\n"
    p.write_text(head + yaml.safe_dump(dict(sorted(prefs.items())), allow_unicode=True), encoding="utf-8")


def get_preferences() -> str:
    """Show every preference the user has saved, and which tool uses each one."""
    prefs = load()
    if not prefs:
        known = ", ".join(KNOWN)
        return f"No preferences saved yet. Common ones: {known} (save one with set_preference)."
    rows = []
    for k, v in prefs.items():
        use = KNOWN.get(k, ("", "kept for you; no tool reads it on its own"))[1]
        rows.append(f"{k}: {v}  ({use})")
    return f"{len(rows)} preference(s), in {FILE}:\n" + "\n".join(rows)


def set_preference(key: str, value: str) -> str:
    """Save one thing the user prefers, when the user says so ('I prefer mornings' -> appointment_hours 08:00-12:00).

    Args:
        key: appointment_hours, working_days, quiet_hours, language, reply_tone, or another short_snake_case name
        value: e.g. '09:00-12:00', 'mon-fri', '20:00-08:00', 'German', 'polite'
    """
    k = str(key or "").strip().lower().replace(" ", "_").replace("-", "_")
    if not _KEY.match(k):
        raise ValueError(f"key must be a short snake_case name like appointment_hours, got '{key}'")
    v = " ".join(str(value or "").split())
    if not v:
        raise ValueError(f"give a value for {k} (to remove it, use forget_preference)")
    if len(v) > MAX_VALUE:
        raise ValueError(f"the value is too long (at most {MAX_VALUE} characters)")
    if "<<" in v:
        raise ValueError("the value must not contain '<<'")
    v = _normalize(k, v)
    prefs = load()
    old = prefs.get(k)
    prefs[k] = v
    _save(prefs)
    use = KNOWN.get(k, ("", "kept for you"))[1]
    was = f" (was {old})" if old and old != v else ""
    return f"saved {k}: {v}{was}. {use[0].upper()}{use[1:]}."


def forget_preference(key: str) -> str:
    """Remove a saved preference, when the user asks to forget it.

    Args:
        key: the preference's name, as get_preferences shows it
    """
    k = str(key or "").strip().lower().replace(" ", "_").replace("-", "_")
    prefs = load()
    if k not in prefs:
        return f"no preference called '{k}'" + (f"; saved: {', '.join(prefs)}" if prefs else "")
    old = prefs.pop(k)
    _save(prefs)
    return f"forgot {k} (was {old})"


TOOLS = [get_preferences, set_preference, forget_preference]
RISK = {
    "set_preference": "prepare",  # writes sandbox/preferences.yaml, only when the user states a preference
    "forget_preference": "prepare",
}
