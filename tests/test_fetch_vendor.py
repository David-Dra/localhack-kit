"""scripts/fetch_vendor.py: only files with the pinned hash are kept, archives are unpacked safely, nothing is
fetched twice. The network is faked (httpx.stream)."""

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import tarfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_vendor", ROOT / "scripts" / "fetch_vendor.py")
fv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fv)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def web(monkeypatch, tmp_path):
    """Fake downloads: {url: bytes}. Returns the list of URLs fetched."""
    files, fetched = {}, []

    @contextlib.contextmanager
    def stream(method, url, **kw):
        fetched.append(url)
        if url not in files:
            raise httpx.HTTPStatusError("404", request=httpx.Request(method, url), response=httpx.Response(404))
        yield httpx.Response(200, content=files[url], request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "stream", stream)
    monkeypatch.setattr(fv, "VENDOR", tmp_path / "vendor")
    monkeypatch.setattr(fv, "MODELS", tmp_path / "models")
    return files, fetched


def tar_bz2(members: dict[str, bytes], link: str | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:bz2") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if link:
            info = tarfile.TarInfo(link)
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return buf.getvalue()


def test_download_keeps_only_the_pinned_hash(web, tmp_path):
    files, fetched = web
    files["https://x/a.bin"] = b"good"
    dest = tmp_path / "a.bin"
    fv.download("https://x/a.bin", sha(b"good"), dest)
    assert dest.read_bytes() == b"good"
    fv.download("https://x/a.bin", sha(b"good"), dest)  # already there: not fetched again
    assert fetched == ["https://x/a.bin"]
    files["https://x/b.bin"] = b"evil"
    with pytest.raises(fv.Mismatch, match="not the pinned"):
        fv.download("https://x/b.bin", sha(b"good"), tmp_path / "b.bin")
    assert not (tmp_path / "b.bin").exists() and not (tmp_path / "b.bin.part").exists()


def test_extract_writes_only_listed_plain_files(tmp_path):
    archive = tmp_path / "a.tar.bz2"
    archive.write_bytes(tar_bz2({"pkg/a.js": b"a", "pkg/other.exe": b"x"}, link="pkg/link"))
    fv.extract(archive, tmp_path / "out", {"pkg/a.js": "a.js"})
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["a.js"]
    with pytest.raises(fv.Mismatch, match="not a plain file"):
        fv.extract(archive, tmp_path / "out2", {"pkg/link": "link"})
    with pytest.raises(fv.Mismatch, match="bad target"):
        fv.extract(archive, tmp_path / "out3", {"pkg/a.js": "../escape.js"})
    with pytest.raises(fv.Mismatch, match="lacks pkg/gone.js"):
        fv.extract(archive, tmp_path / "out4", {"pkg/gone.js": "gone.js"})


def test_fetch_pyodide_checks_core_then_packages(web, monkeypatch):
    files, fetched = web
    monkeypatch.setattr(fv, "PYODIDE_PACKAGES", ("numpy", "pandas"))
    wheels = {"numpy": b"np", "pandas": b"pd", "six": b"six"}
    lock = {
        "packages": {
            "numpy": {"name": "numpy", "version": "1", "file_name": "numpy.whl", "sha256": sha(b"np"), "depends": []},
            "pandas": {
                "name": "pandas",
                "version": "2",
                "file_name": "pandas.whl",
                "sha256": sha(b"pd"),
                "depends": ["numpy", "six"],
            },  # fmt: skip
            "six": {"name": "six", "version": "3", "file_name": "six.whl", "sha256": sha(b"six"), "depends": []},
            "scipy": {"name": "scipy", "version": "4", "file_name": "scipy.whl", "sha256": "0", "depends": []},
        }
    }
    core = {f"pyodide/{n}": b"core" for n in fv.PYODIDE_FILES}
    core["pyodide/pyodide-lock.json"] = json.dumps(lock).encode()
    archive = tar_bz2(core)
    monkeypatch.setattr(fv, "PYODIDE_SHA256", sha(archive))
    files[fv.PYODIDE_URL] = archive
    for name, data in wheels.items():
        files[fv.PACKAGE_URL.format(file=f"{name}.whl")] = data
    assert fv.pyodide_missing() == [f"pyodide {fv.PYODIDE_VERSION}"]
    fv.fetch_pyodide()
    out = fv.pyodide_dir()
    assert sorted(p.name for p in out.glob("*.whl")) == ["numpy.whl", "pandas.whl", "six.whl"]  # not scipy
    assert fv.pyodide_missing() == [] and fv.main(["--check", "pyodide"]) == 0
    assert not (fv.VENDOR / ".downloads" / Path(fv.PYODIDE_URL).name).exists()  # the archive is not kept
    n = len(fetched)
    fv.fetch_pyodide()
    assert len(fetched) == n  # all present: nothing fetched again
    (out / "six.whl").unlink()
    assert fv.pyodide_missing() == ["six.whl"] and fv.main(["--check", "pyodide"]) == 1


def test_wrong_core_hash_fails_and_keeps_nothing(web, monkeypatch, capsys):
    files, _ = web
    files[fv.PYODIDE_URL] = b"tampered"
    assert fv.main(["pyodide"]) == 1
    assert "not the pinned" in capsys.readouterr().err
    assert not fv.pyodide_dir().exists()
    assert fv.main(["nope"]) == 2


def test_vad_and_wakeword(web, monkeypatch):
    files, fetched = web
    vad = tar_bz2({"package/dist/bundle.min.js": b"vad", "package/dist/README.md": b"skip"})
    ort = tar_bz2({"package/dist/ort.wasm.min.js": b"ort"})
    monkeypatch.setattr(fv, "VAD_ARCHIVES", (
        ("https://x/vad-web.tgz", sha(vad), {"package/dist/bundle.min.js": "bundle.min.js"}),
        ("https://x/ort.tgz", sha(ort), {"package/dist/ort.wasm.min.js": "ort.wasm.min.js"}),
    ))  # fmt: skip
    files.update({"https://x/vad-web.tgz": vad, "https://x/ort.tgz": ort})
    assert fv.vad_missing() == ["vad-web.tgz", "ort.tgz"]
    fv.fetch_vad()
    assert sorted(p.name for p in fv.vad_dir().iterdir() if not p.name.startswith(".")) == [
        "bundle.min.js",
        "ort.wasm.min.js",
    ]
    assert fv.vad_missing() == []
    monkeypatch.setattr(fv, "WAKEWORD_FILES", {"a.onnx": sha(b"a"), "b.onnx": sha(b"b")})
    files.update({fv.WAKEWORD_URL.format(file="a.onnx"): b"a", fv.WAKEWORD_URL.format(file="b.onnx"): b"evil"})
    with pytest.raises(fv.Mismatch):
        fv.fetch_wakeword()
    assert fv.wakeword_missing() == ["b.onnx"]
    files[fv.WAKEWORD_URL.format(file="b.onnx")] = b"b"
    fv.fetch_wakeword()
    assert fv.wakeword_missing() == [] and (fv.MODELS / "openwakeword" / "a.onnx").read_bytes() == b"a"
    n = len(fetched)
    assert fv.main(["vad", "wakeword"]) == 0
    assert fetched[n:] == []  # both present: nothing fetched again


def test_diagrams_bundle_keeps_fonts_in_their_folder(web, monkeypatch):
    files, _ = web
    katex = tar_bz2({"package/dist/katex.min.js": b"k", "package/dist/fonts/KaTeX_Main-Regular.woff2": b"f"})
    keep = {"package/dist/katex.min.js": "katex.min.js", "package/dist/fonts/KaTeX_Main-Regular.woff2": "fonts/M.woff2"}
    monkeypatch.setattr(fv, "DIAGRAM_ARCHIVES", (("https://x/katex.tgz", sha(katex), keep),))
    files["https://x/katex.tgz"] = katex
    assert fv.diagrams_missing() == ["katex.tgz"]
    fv.fetch_diagrams()
    assert (fv.diagrams_dir() / "fonts" / "M.woff2").read_bytes() == b"f" and fv.diagrams_missing() == []


def test_ocr_models_are_pinned_by_commit_and_hash(web, monkeypatch):
    files, _ = web
    monkeypatch.setattr(fv, "OCR_FILES", {"det.onnx": ("det_repo", "c0ffee", "inference.onnx", sha(b"det"))})
    url = fv.OCR_HF.format(repo="det_repo", rev="c0ffee", file="inference.onnx")
    assert url == "https://huggingface.co/PaddlePaddle/det_repo/resolve/c0ffee/inference.onnx"
    files[url] = b"tampered"
    with pytest.raises(fv.Mismatch):
        fv.fetch_ocr()
    files[url] = b"det"
    fv.fetch_ocr()
    assert fv.ocr_missing() == [] and (fv.MODELS / "ppocr" / "det.onnx").read_bytes() == b"det"


def test_ocr_file_names_are_the_ones_kit_ocr_loads():
    from kit import ocr

    assert set(fv.OCR_FILES) == {ocr.DET, ocr.REC, ocr.REC_CONFIG}
    assert all(len(rev) == 40 and len(want) == 64 for _, rev, _, want in fv.OCR_FILES.values())


def test_face_model_is_pinned_and_lands_where_kit_faces_loads_it(web, monkeypatch):
    from kit import faces

    files, _ = web
    assert "/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/" in fv.FACES_URL and len(fv.FACES_SHA256) == 64
    monkeypatch.setattr(fv, "FACES_SHA256", sha(b"yunet"))
    files[fv.FACES_URL] = b"not yunet"
    with pytest.raises(fv.Mismatch):
        fv.fetch_faces()
    assert fv.faces_missing() == [fv.FACES_FILE]
    files[fv.FACES_URL] = b"yunet"
    fv.fetch_faces()
    assert fv.faces_missing() == []
    assert fv.faces_path().relative_to(fv.MODELS) == Path("yunet") / fv.FACES_FILE
    looks = Path(faces.__file__).read_text(encoding="utf-8")  # where kit/faces.py looks for it
    assert f'"yunet" / "{fv.FACES_FILE}"' in looks


def test_injection_model_is_pinned_and_named_as_kit_injection_loads_it(web, monkeypatch):
    from kit import injection

    files, _ = web
    assert set(fv.INJECTION_FILES) == {injection.MODEL_FILE, injection.TOKENIZER_FILE}
    assert "/resolve/90c9989b1a342275dd0d1a95aad283c04e075671/onnx/" in fv.INJECTION_URL
    monkeypatch.setattr(fv, "INJECTION_FILES", {"model.onnx": sha(b"m"), "tokenizer.json": sha(b"t")})
    files[fv.INJECTION_URL.format(file="model.onnx")] = b"m"
    files[fv.INJECTION_URL.format(file="tokenizer.json")] = b"changed"
    with pytest.raises(fv.Mismatch):
        fv.fetch_injection()
    assert fv.injection_missing() == ["tokenizer.json"]
    files[fv.INJECTION_URL.format(file="tokenizer.json")] = b"t"
    fv.fetch_injection()
    assert fv.injection_missing() == [] and fv.injection_dir().name == "prompt-injection"


def test_diarize_models_are_pinned_and_named_as_kit_diarize_loads_them(web, monkeypatch):
    from kit import diarize

    files, _ = web
    assert set(fv.DIARIZE_FILES) == {diarize.SEGMENTATION, diarize.EMBEDDING}
    assert all("/resolve/" in url and len(want) == 64 for url, want in fv.DIARIZE_FILES.values())
    pins = {"seg.onnx": ("https://x/seg", sha(b"s")), "emb.onnx": ("https://x/e", sha(b"e"))}
    monkeypatch.setattr(fv, "DIARIZE_FILES", pins)
    files.update({"https://x/seg": b"s", "https://x/e": b"tampered"})
    with pytest.raises(fv.Mismatch):
        fv.fetch_diarize()
    assert fv.diarize_missing() == ["emb.onnx"]
    files["https://x/e"] = b"e"
    fv.fetch_diarize()
    assert fv.diarize_missing() == [] and fv.diarize_dir().name == "diarize"
    assert 'ROOT / "models" / "diarize"' in Path(diarize.__file__).read_text(encoding="utf-8")  # where it looks


def test_barcode_reader_is_pinned_and_never_loads_its_wasm_from_a_cdn():
    (url, want, keep), *rest = fv.BARCODE_ARCHIVES
    assert not rest and url.endswith("/zxing-wasm-3.1.8.tgz") and len(want) == 64
    assert set(keep.values()) == {"zxing-reader.js", "zxing_reader.wasm"}
    js = (ROOT / "web" / "barcode.js").read_text(encoding="utf-8")
    assert 'const DIR = "vendor/barcode/"' in js and "zxing-reader.js" in js
    assert "locateFile: (path) => DIR + path" in js  # zxing-wasm's default is fastly.jsdelivr.net
    assert "http" not in js.replace("https?:", "")  # no URL of its own; https? is the link check
    assert '<script src="barcode.js"></script>' in (ROOT / "web" / "index.html").read_text(encoding="utf-8")


def test_page_font_is_pinned_and_style_css_loads_exactly_its_files():
    (url, want, keep), *rest = fv.FONT_ARCHIVES
    assert not rest and url.endswith("/plus-jakarta-sans-5.3.0.tgz") and len(want) == 64
    assert "font" in fv.BUNDLES and fv.font_dir().name == "font"
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    loaded = set(re.findall(r"url\(vendor/font/([^)]+)\)", css))
    assert loaded == {n for n in keep.values() if n.endswith(".woff2")}
    assert "http" not in css  # no font from a CDN


def test_pinned_diagram_files_cover_what_the_page_loads():
    """web/diagrams.js loads these names from vendor/diagrams/; the KaTeX CSS needs every woff2 font."""
    js = (ROOT / "web" / "diagrams.js").read_text(encoding="utf-8")
    names = {n for _, _, keep in fv.DIAGRAM_ARCHIVES for n in keep.values()}
    for file in ("mermaid.min.js", "katex.min.js", "katex.min.css", "auto-render.min.js"):
        assert file in names and f'"{file}"' in js
    assert len([n for n in names if n.startswith("fonts/")]) == 20
    assert 'securityLevel: "strict"' in js and "trust: false" in js


def test_run_worker_gets_a_csp_that_allows_only_pyodide(cfg):
    from kit.server import create_app

    r = TestClient(create_app(cfg)).get("/run-worker.js")
    assert r.status_code == 200
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp
    assert "connect-src http://testserver/vendor/pyodide/" in csp
    assert "script-src http://testserver/vendor/pyodide/ 'wasm-unsafe-eval'" in csp
    assert "content-security-policy" not in TestClient(create_app(cfg)).get("/run.js").headers


def test_page_files_are_revalidated_so_an_update_is_never_stale(cfg):
    """No heuristic caching of the kit's own JS: after git pull the browser asks again (ETag, 304 if unchanged)."""
    from kit.server import create_app

    client = TestClient(create_app(cfg))
    for path in ("/run.js", "/run-worker.js", "/app.js", "/"):
        r = client.get(path)
        assert r.headers["cache-control"] == "no-cache" and r.headers.get("etag"), path
    etag = client.get("/run.js").headers["etag"]
    assert client.get("/run.js", headers={"If-None-Match": etag}).status_code == 304
