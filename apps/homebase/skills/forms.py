"""homebase forms skill: a personal profile plus filling PDF and text forms from it.

The profile lives in sandbox/profile.yaml. Forms are read from the sandbox; filled copies go to sandbox/out/.
Text forms mark a field as 'Name: ____' or 'Field: Name'. PDF forms use AcroForm fields (pypdf).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

GROUP = "forms"
SANDBOX = Path(__file__).resolve().parents[1] / "sandbox"

PROFILE_FIELDS = ["name", "address", "birth_date", "phone", "email", "iban", "employer", "income"]
# form label (normalised) -> profile key
ALIASES = {
    "name": "name",
    "full_name": "name",
    "fullname": "name",
    "address": "address",
    "street_address": "address",
    "birth_date": "birth_date",
    "birthdate": "birth_date",
    "date_of_birth": "birth_date",
    "dob": "birth_date",
    "phone": "phone",
    "phone_number": "phone",
    "telephone": "phone",
    "email": "email",
    "e_mail": "email",
    "email_address": "email",
    "iban": "iban",
    "bank_account": "iban",
    "employer": "employer",
    "company": "employer",
    "income": "income",
    "annual_income": "income",
    "salary": "income",
}
BLANK = re.compile(r"^(?P<label>[^:\n]+?):\s*_{3,}\s*$")
FIELD = re.compile(r"^Field:\s*(?P<label>.+?)\s*$", re.IGNORECASE)
TABLE = re.compile(r"^\|\s*(?P<label>(?!field\s*\|)[^|\-][^|]*?)\s*\|\s*\|$", re.IGNORECASE)  # "| Phone | |"


def _match(line: str):
    return BLANK.match(line) or FIELD.match(line) or TABLE.match(line)


def _safe(p: str) -> Path:
    root = SANDBOX.resolve()
    if Path(p).is_absolute():
        raise ValueError(f"absolute paths are not allowed ({p}); use a path inside the sandbox")
    full = (root / p).resolve()
    if full != root and root not in full.parents:
        raise ValueError(f"'{p}' is outside the sandbox")
    if not full.is_file():
        raise ValueError(f"no file '{p}' in the sandbox")
    return full


def _key(label: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", label.strip().lower()).strip("_")


def _profile_key(label: str) -> str | None:
    return ALIASES.get(_key(label))


def _load_profile() -> dict:
    f = SANDBOX / "profile.yaml"
    if not f.is_file():
        return {}
    data = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
    return {k: v for k, v in data.items() if v not in (None, "")}


def _fields(path: Path) -> list[str]:
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader

        return list((PdfReader(path).get_fields() or {}).keys())
    labels = []
    for line in path.read_text(encoding="utf-8").splitlines():
        m = _match(line.strip())
        if m:
            labels.append(m.group("label").strip())
    return labels


def get_profile() -> str:
    """Show the saved personal profile used to fill forms.

    Returns:
        One 'field: value' line per known field, or a note that the profile is empty.
    """
    profile = _load_profile()
    if not profile:
        return f"profile is empty; known fields: {', '.join(PROFILE_FIELDS)}"
    return "\n".join(f"{k}: {profile[k]}" for k in PROFILE_FIELDS if k in profile)


def update_profile(field: str, value: str) -> str:
    """Save one field of the personal profile.

    Args:
        field: One of name, address, birth_date, phone, email, iban, employer, income.
        value: The new value.

    Returns:
        A short confirmation.
    """
    key = _profile_key(field)
    if key is None:
        raise ValueError(f"unknown field '{field}'; use one of {', '.join(PROFILE_FIELDS)}")
    profile = _load_profile()
    profile[key] = value
    SANDBOX.mkdir(parents=True, exist_ok=True)
    (SANDBOX / "profile.yaml").write_text(
        yaml.safe_dump(profile, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return f"saved {key}"


def list_form_fields(path: str) -> str:
    """List the fields a form asks for.

    Args:
        path: The form inside the sandbox: a PDF with form fields, or a text/markdown file.

    Returns:
        One field per line, or a note that none were found.
    """
    labels = _fields(_safe(path))
    return "\n".join(labels) if labels else f"no form fields found in {path}"


def missing_fields(path: str) -> str:
    """List the fields of a form the profile cannot fill.

    Args:
        path: The form inside the sandbox.

    Returns:
        The missing fields, or a note that the profile covers every field.
    """
    profile = _load_profile()
    missing = [lab for lab in _fields(_safe(path)) if _profile_key(lab) not in profile]
    return "missing: " + ", ".join(missing) if missing else "the profile covers every field"


def fill_form(path: str) -> str:
    """Fill a form from the personal profile into a copy in sandbox/out/.

    Args:
        path: The form inside the sandbox.

    Returns:
        Where the copy was saved, which fields were filled and which are missing.
    """
    src = _safe(path)
    profile = _load_profile()
    out_dir = SANDBOX / "out"
    out_dir.mkdir(parents=True, exist_ok=True)
    dst = out_dir / f"{src.stem}_filled{src.suffix}"
    filled: list[str] = []
    missing: list[str] = []

    if src.suffix.lower() == ".pdf":
        from pypdf import PdfReader, PdfWriter

        writer = PdfWriter(clone_from=PdfReader(src))
        values = {}
        for lab in (writer.get_fields() or {}).keys():
            key = _profile_key(lab)
            if key in profile:
                values[lab] = str(profile[key])
                filled.append(lab)
            else:
                missing.append(lab)
        if values:
            for page in writer.pages:
                writer.update_page_form_field_values(page, values, auto_regenerate=False)
        writer.set_need_appearances_writer(True)
        with dst.open("wb") as f:
            writer.write(f)
    else:
        lines = []
        for line in src.read_text(encoding="utf-8").splitlines():
            m = _match(line.strip())
            if m:
                lab = m.group("label").strip()
                key = _profile_key(lab)
                if key in profile:
                    line = f"| {lab} | {profile[key]} |" if m.re is TABLE else f"{lab}: {profile[key]}"
                    filled.append(lab)
                else:
                    missing.append(lab)
            lines.append(line)
        dst.write_text("\n".join(lines) + "\n", encoding="utf-8")

    rel = dst.relative_to(SANDBOX).as_posix()
    return f"saved {rel}; filled: {', '.join(filled) or 'none'}; missing: {', '.join(missing) or 'none'}"


TOOLS = [get_profile, update_profile, list_form_fields, missing_fields, fill_form]
RISK = {"update_profile": "prepare", "fill_form": "prepare"}
