"""photos skill: the photos in the private inbox (sandbox/photos/), read, described, filed and cleaned on this machine.

OCR and face blurring run locally (kit/ocr.py, kit/faces.py); describe_photo asks the profile's vision model through
kit/llm.py. Every path stays inside the sandbox; outputs go to sandbox/docs/ and sandbox/out/.
Text read from a photo (OCR or the vision model's answer) comes back as an untrusted block (skills/_trust.py).
"""

from __future__ import annotations

import base64
import importlib.util
import re
from pathlib import Path

from kit import faces, llm, ocr
from kit.prompts import render

GROUP = "photos"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"
APP_DIR = Path(__file__).resolve().parents[1]
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif", ".tif", ".tiff"}
MIME = {".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".webp": "webp", ".gif": "gif", ".bmp": "bmp"}

_spec = importlib.util.spec_from_file_location("kit_homebase_trust", Path(__file__).with_name("_trust.py"))
trust = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trust)

# Words that mark each document type; the type with the most hits wins.
TYPES = {
    "fine": ("fine", "penalty", "parking", "speeding", "violation", "bußgeld", "verwarnung", "citation"),
    "invoice": ("invoice", "rechnung", "due date", "payable", "invoice no", "iban", "amount due", "bill to"),
    "receipt": ("receipt", "total", "cash", "change", "subtotal", "vat", "thank you", "kassenbon", "quittung"),
    "letter": ("dear", "sincerely", "regards", "sehr geehrte", "mit freundlichen", "yours"),
}
DATE_PATTERNS = (
    r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b",  # 2026-12-11
    r"\b(\d{1,2})[./](\d{1,2})[./](\d{4})\b",  # 11.12.2026 or 11/12/2026 (day first)
)


def _cfg():
    from kit.config import load_config

    return load_config()


def _safe(p: str) -> Path:
    root = SANDBOX.resolve()
    if Path(p).is_absolute():
        raise ValueError(f"absolute paths are not allowed ({p}); use a path like 'photos/receipt.jpg'")
    full = (root / p).resolve()
    if not full.is_relative_to(root):
        raise ValueError(f"'{p}' is outside the sandbox")
    return full


def _photo(path: str) -> Path:
    full = _safe(path)
    if not full.is_file() and (SANDBOX / "photos" / path).is_file():
        full = _safe(f"photos/{path}")
    if not full.is_file():
        raise ValueError(f"no photo '{path}'; call list_photos to see the photos")
    if full.suffix.lower() not in IMAGE_EXT:
        raise ValueError(f"'{path}' is not a photo")
    return full


def _rel(full: Path) -> str:
    return full.relative_to(SANDBOX.resolve()).as_posix()


def _ocr_text(full: Path) -> str:
    if not ocr.available():
        raise ValueError("the OCR models are missing (setup, or python scripts/fetch_vendor.py ocr)")
    text, _score, _ms = ocr.read_data_url(base64.b64encode(full.read_bytes()).decode("ascii"))
    return text


def detect_type(text: str) -> str:
    low = text.lower()
    hits = {name: sum(low.count(w) for w in words) for name, words in TYPES.items()}
    best = max(hits, key=hits.get)
    return best if hits[best] else "letter"


def detect_date(text: str) -> str:
    """The first date in the text as YYYY-MM-DD, or '' when there is none."""
    found: list[tuple[int, str]] = []
    for i, pat in enumerate(DATE_PATTERNS):
        for m in re.finditer(pat, text):
            a, b, c = (int(x) for x in m.groups())
            y, mo, d = (a, b, c) if i == 0 else (c, b, a)
            if 1 <= mo <= 12 and 1 <= d <= 31:
                found.append((m.start(), f"{y:04d}-{mo:02d}-{d:02d}"))
    return min(found)[1] if found else ""


def list_photos() -> str:
    """List the photos in the inbox (sandbox/photos/), with their size.

    Returns:
        One line per photo: its path for the other photo tools, and its size in KB.
    """
    root = SANDBOX / "photos"
    files = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXT) if root.is_dir() else []
    if not files:
        return "no photos in the inbox (sandbox/photos/ is empty)"
    return "\n".join(f"{_rel(p.resolve())}  ({max(1, p.stat().st_size // 1024)} KB)" for p in files)


def read_photo_text(path: str) -> str:
    """Read the exact text in a photo, line by line, on this computer (fast OCR, about a second).

    Args:
        path: the photo, as list_photos shows it, e.g. 'photos/receipt.jpg'
    """
    full = _photo(path)
    text = _ocr_text(full)
    return trust.wrap(text, f"photo {_rel(full)} (text read by OCR)") if text else "no text found in the photo"


def describe_photo(path: str, question: str = "What does this photo show?") -> str:
    """Ask the vision model about a photo: describe it, count things, or find something in it.

    Args:
        path: the photo, as list_photos shows it, e.g. 'photos/fridge.jpg'
        question: what to find out, e.g. 'who sent this letter and what do they want?'
    """
    full = _photo(path)
    mime = MIME.get(full.suffix.lower(), "jpeg")
    url = f"data:image/{mime};base64," + base64.b64encode(full.read_bytes()).decode("ascii")
    prompt = render(APP_DIR, "_photo", question=str(question))
    messages = [
        {
            "role": "user",
            "content": [{"type": "text", "text": prompt}, {"type": "image_url", "image_url": {"url": url}}],
        }
    ]
    r = llm.chat(_cfg(), messages, role="vision")
    if not r.text:
        return "(the vision model gave no answer)"
    return trust.wrap(r.text, f"photo {_rel(full)} (the vision model's description)")


def photo_to_document(path: str) -> str:
    """Turn a photo of paper (letter, receipt, fine, invoice) into a text document in sandbox/docs/.

    Args:
        path: the photo, as list_photos shows it, e.g. 'photos/parking.jpg'
    """
    full = _photo(path)
    text = _ocr_text(full)
    if not text:
        raise ValueError(f"no text found in '{path}'; it may not be a document")
    kind, date = detect_type(text), detect_date(text)
    out = SANDBOX / "docs" / f"{full.stem}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    head = f"---\ntype: {kind}\ndate: {date or 'unknown'}\nsource: {_rel(full)}\n---\n\n"
    out.write_text(head + text + "\n", encoding="utf-8")
    return f"saved docs/{out.name}: a {kind}, dated {date or 'unknown'}, {len(text.splitlines())} lines of text"


def blur_faces_in_photo(path: str) -> str:
    """Pixelate every face in a photo, on this computer, so it can be shared. Saves a copy in sandbox/out/.

    Args:
        path: the photo, as list_photos shows it, e.g. 'photos/party.jpg'
    """
    if not faces.available():
        raise ValueError("the face model is missing (setup, or python scripts/fetch_vendor.py faces)")
    full = _photo(path)
    png, n, ms = faces.blur_faces(full.read_bytes())
    if not n:
        return f"no faces found in '{path}' ({ms} ms); nothing was saved"
    out = SANDBOX / "out" / f"{full.stem}-blurred.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(png)
    return f"{n} face{'s' if n != 1 else ''} pixelated in {ms} ms; saved out/{out.name}"


def strip_metadata(path: str) -> str:
    """Save a copy of a photo without its hidden metadata (EXIF: GPS location, camera, time) in sandbox/out/.

    Args:
        path: the photo, as list_photos shows it, e.g. 'photos/beach.jpg'
    """
    from PIL import Image, ImageOps

    full = _photo(path)
    with Image.open(full) as img:
        had = bool(img.getexif()) or "exif" in img.info
        upright = ImageOps.exif_transpose(img)  # keep the photo the right way up once the rotation tag is gone
        clean = Image.frombytes(upright.mode, upright.size, upright.tobytes())  # pixels only, no info/EXIF
    ext = full.suffix.lower() if full.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") else ".png"
    out = SANDBOX / "out" / f"{full.stem}-clean{ext}"
    out.parent.mkdir(parents=True, exist_ok=True)
    if ext in (".jpg", ".jpeg") and clean.mode not in ("RGB", "L"):
        clean = clean.convert("RGB")
    clean.save(out, quality=95) if ext in (".jpg", ".jpeg", ".webp") else clean.save(out)
    return f"saved out/{out.name} {'without its metadata (EXIF/GPS removed)' if had else '(it had no metadata)'}"


TOOLS = [list_photos, read_photo_text, describe_photo, photo_to_document, blur_faces_in_photo, strip_metadata]
RISK = {"photo_to_document": "prepare", "blur_faces_in_photo": "prepare", "strip_metadata": "prepare"}
