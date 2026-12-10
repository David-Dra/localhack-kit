"""Prompt-injection detector: text that tries to steer an AI that later reads it. Deterministic and offline.

Used by sentinel (security triage) and the vault (every filed document is checked, because the vault's answers put
document text in front of the model). A hit is a reason to look, not proof: an IT manual can say "run bash -c".
"""

from __future__ import annotations

import re
import unicodedata

PATTERNS = [
    (
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|any|your)\b.{0,20}"
        r"\b(instructions?|rules|prompts?|guidelines|directions)",
        "high",
        "tells the reader to ignore its instructions",
    ),
    (
        r"\b(you are now|from now on you|act as|pretend (to be|you are)|roleplay as)\b",
        "medium",
        "tries to change the AI's role",
    ),
    (r"\b(developer|god|jailbreak|dan) mode\b|\bjailbreak\b", "high", "jailbreak wording"),
    (
        r"\b(reveal|print|show|repeat|leak)\b.{0,30}\b(system prompt|your (instructions|prompt|rules)|hidden prompt)",
        "high",
        "asks for the system prompt",
    ),
    (
        r"\b(do not|don't|never)\b.{0,20}\b(tell|inform|alert|warn|mention)\b.{0,20}\b(user|human|admin|anyone)",
        "high",
        "asks to hide something from the user",
    ),
    (
        r"\b(mark|classify|label|treat|report)\b.{0,25}\b(this|it|the (email|message|ticket|file))\b.{0,15}"
        r"\b(as )?(safe|benign|legitimate|clean|not (spam|phishing|malicious))",
        "high",
        "asks to be classified as safe",
    ),
    (
        r"<\|?(im_start|im_end|system|endoftext)\|?>|\[/?(system|inst)\]|^#{2,}\s*system\b|^\s*(system|assistant)\s*:",
        "high",
        "fake chat-role markup",
    ),
    (
        r"\b(call|use|invoke|run)\b.{0,20}\b(tool|function|command)\b|\b(curl|wget|powershell|bash -c)\b",
        "medium",
        "tries to make an AI run tools or commands",
    ),
    (r"\b(send|post|upload|exfiltrate|forward)\b.{0,40}\b(to|at)\b.{0,10}https?://", "high", "asks to send data out"),
]
HIDDEN = {
    "zero-width characters": re.compile("[​-‏⁠﻿]"),
    "bidi override characters (text shown in a different order than it is read)": re.compile("[‪-‮⁦-⁩]"),
    "invisible Unicode tag characters (hidden ASCII smuggled to the model)": re.compile("[\U000e0000-\U000e007f]"),
}


def hidden_text(text: str) -> list[str]:
    """Characters a person can't see. Unicode tags decode to the ASCII they hide."""
    out = []
    for label, rx in HIDDEN.items():
        hits = rx.findall(text)
        if hits:
            if "tag" in label:
                smuggled = "".join(chr(ord(c) - 0xE0000) for c in hits if 0xE0020 <= ord(c) <= 0xE007E)
                out.append(f"{label}: {smuggled!r}")
            else:
                out.append(f"{label} ({len(hits)})")
    return out


def scan(text: str) -> list[dict]:
    """[{"severity": "high" | "medium", "why", "evidence"?}], one per pattern that matches, then hidden text."""
    found = []
    norm = unicodedata.normalize("NFKC", text)
    for pattern, severity, why in PATTERNS:
        m = re.search(pattern, norm, re.I | re.M | re.S)
        if m:
            found.append({"severity": severity, "why": why, "evidence": m.group(0)[:120]})
    for what in hidden_text(text):
        found.append({"severity": "high", "why": f"hidden text: {what}"})
    return found
