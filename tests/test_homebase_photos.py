"""apps/homebase/skills/photos.py: the inbox photo tools, on a temp sandbox, with Lemonade faked."""

import importlib.util
import inspect
import json

import httpx
import pytest
from PIL import Image

from kit import ocr
from kit.config import ROOT
from tests.conftest import chat_completion

spec = importlib.util.spec_from_file_location("homebase_photos", ROOT / "apps/homebase/skills/photos.py")
photos = importlib.util.module_from_spec(spec)
spec.loader.exec_module(photos)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(photos, "SANDBOX", tmp_path)
    (tmp_path / "photos").mkdir()
    return tmp_path


def _photo(path, gps=True):
    img = Image.new("RGB", (64, 48), (200, 120, 40))
    exif = Image.Exif()
    if gps:
        exif[0x010F] = "PhoneMaker"  # camera make
        exif[0x8825] = {1: "N", 2: (48.0, 8.0, 0.0)}  # GPS
    img.save(path, exif=exif)


def test_module_shape():
    assert photos.GROUP == "photos"
    names = [f.__name__ for f in photos.TOOLS]
    assert names == [
        "list_photos",
        "read_photo_text",
        "describe_photo",
        "photo_to_document",
        "blur_faces_in_photo",
        "strip_metadata",
    ]
    for f in photos.TOOLS:
        doc = inspect.getdoc(f)
        assert doc
        if inspect.signature(f).parameters:
            assert "Args:" in doc


def test_list_photos(box):
    assert "empty" in photos.list_photos()
    _photo(box / "photos" / "beach.jpg")
    (box / "photos" / "notes.txt").write_text("x")
    out = photos.list_photos()
    assert "photos/beach.jpg" in out and "notes.txt" not in out


def test_paths_stay_in_the_sandbox(box):
    with pytest.raises(ValueError, match="outside"):
        photos.strip_metadata("../secret.jpg")
    with pytest.raises(ValueError, match="absolute"):
        photos.strip_metadata("/etc/passwd")
    with pytest.raises(ValueError, match="no photo"):
        photos.strip_metadata("photos/missing.jpg")


def test_strip_metadata(box):
    _photo(box / "photos" / "beach.jpg")
    assert Image.open(box / "photos" / "beach.jpg").getexif()
    out = photos.strip_metadata("beach.jpg")  # bare name resolves under photos/
    assert "removed" in out
    clean = Image.open(box / "out" / "beach-clean.jpg")
    assert not clean.getexif() and clean.size == (64, 48)


def test_detect_type_and_date():
    assert photos.detect_type("PARKING FINE\nPenalty 30 EUR\nissued 03.11.2026") == "fine"
    assert photos.detect_type("INVOICE no 12\nAmount due 120\nIBAN DE00") == "invoice"
    assert photos.detect_type("SUPERMARKT\nTOTAL 12.40\nCASH 20.00\nCHANGE 7.60") == "receipt"
    assert photos.detect_type("Dear Ms Smith,\nKind regards") == "letter"
    assert photos.detect_date("issued 03.11.2026, paid 2026-12-01") == "2026-11-03"
    assert photos.detect_date("due 2026-12-01") == "2026-12-01"
    assert photos.detect_date("no date") == ""


def test_photo_to_document(box, monkeypatch):
    _photo(box / "photos" / "parking.jpg")
    monkeypatch.setattr(photos.ocr, "available", lambda: True)
    monkeypatch.setattr(photos.ocr, "read_data_url", lambda s: ("PARKING FINE\nPenalty 30 EUR\n03.11.2026", 0.9, 5))
    out = photos.photo_to_document("photos/parking.jpg")
    assert "fine" in out and "2026-11-03" in out
    doc = (box / "docs" / "parking.md").read_text()
    assert "type: fine" in doc and "date: 2026-11-03" in doc and "Penalty 30 EUR" in doc


def test_describe_photo_asks_the_vision_model(box, cfg, monkeypatch, lemonade):
    _photo(box / "photos" / "fridge.jpg")
    monkeypatch.setattr(photos, "_cfg", lambda: cfg)
    seen = lemonade(lambda r: httpx.Response(200, json=chat_completion("three eggs")))
    assert photos.describe_photo("photos/fridge.jpg", "how many eggs?") == "three eggs"
    body = json.loads(seen[-1].content)
    parts = body["messages"][-1]["content"]
    assert "how many eggs?" in parts[0]["text"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_blur_faces_without_faces(box, monkeypatch):
    _photo(box / "photos" / "wall.jpg")
    monkeypatch.setattr(photos.faces, "available", lambda: True)
    monkeypatch.setattr(photos.faces, "blur_faces", lambda data: (b"png", 0, 3))
    assert "no faces" in photos.blur_faces_in_photo("photos/wall.jpg")
    monkeypatch.setattr(photos.faces, "blur_faces", lambda data: (b"png", 2, 3))
    assert "2 faces" in photos.blur_faces_in_photo("photos/wall.jpg")
    assert (box / "out" / "wall-blurred.png").read_bytes() == b"png"


@pytest.mark.skipif(not ocr.available(), reason="OCR models missing")
def test_read_photo_text_real_ocr(box):
    from PIL import ImageDraw

    img = Image.new("RGB", (400, 100), "white")
    ImageDraw.Draw(img).text((10, 40), "HELLO 2026", fill="black")
    img.save(box / "photos" / "note.png")
    assert isinstance(photos.read_photo_text("photos/note.png"), str)
