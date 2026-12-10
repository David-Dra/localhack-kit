"""Fetch the files the kit uses but does not ship, each checked against a pinned SHA-256 before it is kept.

    python scripts/fetch_vendor.py              # everything (the setup scripts run this)
    python scripts/fetch_vendor.py pyodide      # one bundle
    python scripts/fetch_vendor.py --check      # report what is missing, download nothing

Browser files go to web/vendor/ and are git-ignored. The kit never downloads at runtime: a missing file means the
feature says "run setup" instead. A bundle that is already present with the pinned hash is not fetched again.
How each pin was checked: docs/dependencies.md. A file whose hash differs is deleted and the script fails.

Bundles:
  pyodide   Python in the browser for ▶ Run under code answers (web/run.js): Pyodide's core release from GitHub,
            plus numpy, pandas and matplotlib (+ their dependencies) checked against the hashes in Pyodide's own
            lock file.
  vad       👂 hands-free: hears when you start and stop speaking, in the page (web/handsfree.js). Silero VAD via
            @ricky0123/vad-web and onnxruntime-web, from the npm registry (tarball hashes = npm's integrity).
  diagrams  ```mermaid blocks drawn as diagrams and $$…$$ / \\(…\\) as formulas in answers (web/diagrams.js):
            mermaid 12.3.0 and KaTeX 0.19.1 (+ its woff2 fonts) from the npm registry.
  wakeword  "Hey Jarvis" before a hands-free question (kit/wake.py): openWakeWord's v0.5.1 ONNX models, into
            models/openwakeword/ (git-ignored). The models are CC BY-NC-SA 4.0: not for commercial use.
  cutout    ✂ background removal (kit/cutout.py): IS-Net "isnet-general-use" from rembg's release (~180 MB),
            into models/rembg/.
  ocr       fast OCR (kit/ocr.py): PaddlePaddle's PP-OCRv5 mobile detection + Latin recognition ONNX models from
            Hugging Face at a fixed commit (~13 MB), into models/ppocr/. Apache-2.0.
  faces     🙈 blur faces (kit/faces.py): OpenCV Zoo's YuNet face detector (2023mar ONNX, ~230 KB) from Hugging
            Face at a fixed commit, into models/yunet/. MIT.
  injection the prompt-injection classifier (kit/injection.py): ProtectAI's deberta-v3-base-prompt-injection-v2 ONNX
            export and its tokenizer.json from Hugging Face at a fixed commit (~740 MB), into
            models/prompt-injection/. Apache-2.0.
  diarize   who spoke when (kit/diarize.py, with the sherpa-onnx package): pyannote segmentation-3.0 (MIT) and
            3D-Speaker's ERes2Net English speaker embedding (Apache-2.0) ONNX models from Hugging Face at fixed
            commits (~32 MB), into models/diarize/.
  barcode   🔳 QR codes and barcodes in photos, read in the page (web/barcode.js): zxing-wasm 3.1.8's reader build
            (JS + .wasm, ~1 MB) from the npm registry, into web/vendor/barcode/. MIT.
  font      the page font: Plus Jakarta Sans (variable weight, Latin + Latin Extended woff2, ~50 KB) from
            @fontsource-variable/plus-jakarta-sans 5.3.0 on the npm registry, into web/vendor/font/. OFL-1.1.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tarfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "web" / "vendor"
STAMP = ".sha256"  # in each extracted folder: the hash of the archive it came from

PYODIDE_VERSION = "314.0.8"
PYODIDE_URL = (
    f"https://github.com/pyodide/pyodide/releases/download/{PYODIDE_VERSION}/pyodide-core-{PYODIDE_VERSION}.tar.bz2"
)
PYODIDE_SHA256 = "ff3e5f9d9bc8e98ff30b99515535fc24d375994f47a978c61975d653e162ca37"
PYODIDE_FILES = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")
PYODIDE_PACKAGES = ("numpy", "pandas", "matplotlib")  # their dependencies come along (pyodide-lock.json "depends")
PACKAGE_URL = f"https://cdn.jsdelivr.net/pyodide/v{PYODIDE_VERSION}/full/{{file}}"

NPM = "https://registry.npmjs.org"
# npm tarballs: SHA-256 recorded after the tarball matched the registry's sha512 `integrity`. Each picked version
# was at least two weeks old when pinned (a fresh release has had no time to be noticed if it is bad).
KATEX_FONTS = (
    "AMS-Regular Caligraphic-Bold Caligraphic-Regular Fraktur-Bold Fraktur-Regular Main-Bold Main-BoldItalic "
    "Main-Italic Main-Regular Math-BoldItalic Math-Italic SansSerif-Bold SansSerif-Italic SansSerif-Regular "
    "Script-Regular Size1-Regular Size2-Regular Size3-Regular Size4-Regular Typewriter-Regular"
).split()
BARCODE_ARCHIVES = (  # (url, sha256, {member: name in web/vendor/barcode})
    (
        f"{NPM}/zxing-wasm/-/zxing-wasm-3.1.8.tgz",
        "065e4b2a8130ea520428ca08510ca8ef48acb84d7900a64cfc1cf3909ed3695a",
        {
            "package/dist/iife/reader/index.js": "zxing-reader.js",
            "package/dist/reader/zxing_reader.wasm": "zxing_reader.wasm",
        },
    ),
)
FONT_ARCHIVES = (  # (url, sha256, {member: name in web/vendor/font}); web/style.css has the @font-face rules
    (
        f"{NPM}/@fontsource-variable/plus-jakarta-sans/-/plus-jakarta-sans-5.3.0.tgz",
        "271d7863880f0de211d9d44534e16907fba50cf6d47245de1938ff392ab5a30a",
        {
            "package/files/plus-jakarta-sans-latin-wght-normal.woff2": "plus-jakarta-sans-latin.woff2",
            "package/files/plus-jakarta-sans-latin-ext-wght-normal.woff2": "plus-jakarta-sans-latin-ext.woff2",
            "package/LICENSE": "LICENSE-OFL.txt",
        },
    ),
)
DIAGRAM_ARCHIVES = (  # (url, sha256, {member: name in web/vendor/diagrams})
    (
        f"{NPM}/mermaid/-/mermaid-12.3.0.tgz",
        "be0684e8d20bfc874df12c0f04927a5c482f57f2200eec54cca52a4583fd4040",
        {"package/dist/mermaid.min.js": "mermaid.min.js"},
    ),
    (
        f"{NPM}/katex/-/katex-0.19.1.tgz",
        "24da5a599eb2fcede2e270b99a6ff48bca816beecc95feeb84e8cccbd1bb34fd",
        {
            "package/dist/katex.min.js": "katex.min.js",
            "package/dist/katex.min.css": "katex.min.css",
            "package/dist/contrib/auto-render.min.js": "auto-render.min.js",
            **{f"package/dist/fonts/KaTeX_{f}.woff2": f"fonts/KaTeX_{f}.woff2" for f in KATEX_FONTS},
        },
    ),
)
VAD_ARCHIVES = (  # (url, sha256, {member: name in web/vendor/vad})
    (
        f"{NPM}/@ricky0123/vad-web/-/vad-web-0.0.31.tgz",
        "d1a211cf1a2ed26297da52cc08de79e75d79838a274bfc6de546feb1f828c940",
        {f"package/dist/{n}": n for n in ("bundle.min.js", "vad.worklet.bundle.min.js", "silero_vad_v5.onnx")},
    ),
    (
        f"{NPM}/onnxruntime-web/-/onnxruntime-web-1.31.1.tgz",
        "bdccdb9fbb9ab537247c0c734e9b1d2b1b338b4f2a09faa58f0dc1cfa27c312c",
        {
            f"package/dist/{n}": n
            for n in ("ort.wasm.min.js", "ort-wasm-simd-threaded.wasm", "ort-wasm-simd-threaded.mjs")
        },  # fmt: skip  # noqa: E501
    ),
)

MODELS = ROOT / "models"
WAKEWORD_URL = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/{file}"
WAKEWORD_FILES = {  # SHA-256 of the first download (the release publishes none), 2026-12-10
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
}

# PaddlePaddle's own ONNX exports, at a fixed commit; .onnx hashes = Hugging Face's LFS SHA-256, .yml recorded.
OCR_HF = "https://huggingface.co/PaddlePaddle/{repo}/resolve/{rev}/{file}"
OCR_FILES = {  # name in models/ppocr: (repo, commit, file in the repo, sha256)
    "PP-OCRv5_mobile_det.onnx": (
        "PP-OCRv5_mobile_det_onnx", "e6f4fa85f00e168c862bc462aebca69eef9b3d3d", "inference.onnx",
        "a431985659dc921974177a95adcfbb90fd9e51989a5e04d70d0b75f597b6e61d",
    ),
    "latin_PP-OCRv5_mobile_rec.onnx": (
        "latin_PP-OCRv5_mobile_rec_onnx", "89d3a50e2c27e2e7cceeab0e944c25c807d5db4f", "inference.onnx",
        "7888113072263cb471b93f66dd5e2ad70548dc526fa1ace760d0d973dd121498",
    ),
    "latin_PP-OCRv5_mobile_rec.yml": (
        "latin_PP-OCRv5_mobile_rec_onnx", "89d3a50e2c27e2e7cceeab0e944c25c807d5db4f", "inference.yml",
        "0bbe984570f597af3638e50bdf2e8276f3ab26a61966096538b3b0d1849f5c84",
    ),
}  # fmt: skip
# OpenCV Zoo's own Hugging Face copy of YuNet, at a fixed commit; the hash = Hugging Face's LFS SHA-256.
FACES_FILE = "face_detection_yunet_2023mar.onnx"
FACES_URL = (
    f"https://huggingface.co/opencv/face_detection_yunet/resolve/3cc26e7f1014a5ee5d74a42acee58bafc9d0a310/{FACES_FILE}"
)
FACES_SHA256 = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"
# ProtectAI's own ONNX export, at a fixed commit; model.onnx = Hugging Face's LFS SHA-256, tokenizer.json recorded.
INJECTION_URL = (
    "https://huggingface.co/protectai/deberta-v3-base-prompt-injection-v2/resolve/"
    "90c9989b1a342275dd0d1a95aad283c04e075671/onnx/{file}"
)
# sherpa-onnx's maintainer's Hugging Face copies, at fixed commits; hashes = Hugging Face's LFS SHA-256.
DIARIZE_FILES = {  # name in models/diarize: (url, sha256)
    "pyannote-segmentation-3.0.onnx": (
        "https://huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0/resolve/"
        "9403a6902bb58e3d5ae8c7e77c3422de279db2e0/model.onnx",
        "220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079",
    ),
    "3dspeaker-eres2net-en-voxceleb-16k.onnx": (
        "https://huggingface.co/csukuangfj/speaker-embedding-models/resolve/"
        "7829dca2f727a909e19d85983779c16db91a8f98/3dspeaker_speech_eres2net_sv_en_voxceleb_16k.onnx",
        "c4947caf150b8502fdd75bbe4089b971ab1ec42e90ee3ba547faca2cde44d9ee",
    ),
}
INJECTION_FILES = {
    "model.onnx": "f0ea7f239f765aedbde7c9e163a7cb38a79c5b8853d3f76db5152172047b228c",
    "tokenizer.json": "752fe5f0d5678ad563e1bd2ecc1ddf7a3ba7e2024d0ac1dba1a72975e26dff2f",
}
CUTOUT_FILE = "isnet-general-use.onnx"
CUTOUT_URL = f"https://github.com/danielgatis/rembg/releases/download/v0.0.0/{CUTOUT_FILE}"
# rembg 2.0.91 pins md5 fc16ebd8b0c10d971d3513d564d01e29 for this file; the download matched it, 2026-12-10.
CUTOUT_SHA256 = "60920e99c45464f2ba57bee2ad08c919a52bbf852739e96947fbb4358c0d964a"


class Mismatch(Exception):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, want: str, dest: Path) -> Path:
    """dest, fetched from url unless it is already there with the right hash. Fails on any other hash."""
    if dest.is_file() and sha256(dest) == want:
        return dest
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    h = hashlib.sha256()
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as r, part.open("wb") as f:
        r.raise_for_status()
        for chunk in r.iter_bytes(1 << 20):
            h.update(chunk)
            f.write(chunk)
    if h.hexdigest() != want:
        part.unlink()
        raise Mismatch(f"{url}: SHA-256 {h.hexdigest()} is not the pinned {want}. Nothing was kept.")
    part.replace(dest)
    return dest


def extract(archive: Path, out: Path, keep: dict[str, str]) -> None:
    """Copy the listed members (archive path -> name in out) out of a tar. Nothing else is written, links never."""
    with tarfile.open(archive) as tar:
        found = set()
        for m in tar.getmembers():
            if m.name not in keep:
                continue
            if not m.isfile():
                raise Mismatch(f"{archive.name}: {m.name} is not a plain file")
            name = PurePosixPath(keep[m.name])
            if name.is_absolute() or ".." in name.parts:
                raise Mismatch(f"bad target {name}")
            target = out / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
            found.add(m.name)
    if missing := set(keep) - found:
        raise Mismatch(f"{archive.name} lacks {', '.join(sorted(missing))}")


def _unpacked(out: Path, want: str, names) -> bool:
    stamp = out / STAMP
    return stamp.is_file() and stamp.read_text().strip() == want and all((out / n).is_file() for n in names)


# ---------- pyodide ----------
def pyodide_dir() -> Path:
    return VENDOR / "pyodide"


def pyodide_packages(lock: dict) -> list[dict]:
    """PYODIDE_PACKAGES and everything they depend on, as lock entries."""
    packages, todo, seen = lock["packages"], list(PYODIDE_PACKAGES), []
    while todo:
        name = todo.pop()
        if name not in seen:
            seen.append(name)
            todo += packages[name]["depends"]
    return [packages[n] for n in sorted(seen)]


def pyodide_missing() -> list[str]:
    out = pyodide_dir()
    if not _unpacked(out, PYODIDE_SHA256, PYODIDE_FILES):
        return [f"pyodide {PYODIDE_VERSION}"]
    lock = json.loads((out / "pyodide-lock.json").read_text())
    return [p["file_name"] for p in pyodide_packages(lock) if not (out / p["file_name"]).is_file()]


def fetch_pyodide() -> None:
    out = pyodide_dir()
    if not _unpacked(out, PYODIDE_SHA256, PYODIDE_FILES):
        archive = download(PYODIDE_URL, PYODIDE_SHA256, VENDOR / ".downloads" / PurePosixPath(PYODIDE_URL).name)
        shutil.rmtree(out, ignore_errors=True)
        extract(archive, out, {f"pyodide/{n}": n for n in PYODIDE_FILES})
        (out / STAMP).write_text(PYODIDE_SHA256 + "\n")
        archive.unlink()
    # The lock file came out of the archive checked above, so its hashes can be trusted for the packages.
    lock = json.loads((out / "pyodide-lock.json").read_text())
    for p in pyodide_packages(lock):
        download(PACKAGE_URL.format(file=p["file_name"]), p["sha256"], out / p["file_name"])
    names = ", ".join(f"{p['name']} {p['version']}" for p in pyodide_packages(lock))
    print(f"  ok   pyodide {PYODIDE_VERSION} with {names} -> {out}")


# ---------- vad ----------
def _archive_unpacked(out: Path, url: str, want: str, keep: dict[str, str]) -> bool:
    stamp = out / f"{STAMP}-{PurePosixPath(url).name}"
    return stamp.is_file() and stamp.read_text().strip() == want and all((out / n).is_file() for n in keep.values())


def _archives_missing(out: Path, archives) -> list[str]:
    return [PurePosixPath(u).name for u, want, keep in archives if not _archive_unpacked(out, u, want, keep)]


def _fetch_archives(out: Path, archives) -> None:
    for url, want, keep in archives:
        if _archive_unpacked(out, url, want, keep):
            continue
        archive = download(url, want, VENDOR / ".downloads" / PurePosixPath(url).name)
        extract(archive, out, keep)
        (out / f"{STAMP}-{PurePosixPath(url).name}").write_text(want + "\n")
        archive.unlink()


def vad_dir() -> Path:
    return VENDOR / "vad"


def vad_missing() -> list[str]:
    return _archives_missing(vad_dir(), VAD_ARCHIVES)


def fetch_vad() -> None:
    _fetch_archives(vad_dir(), VAD_ARCHIVES)
    print(f"  ok   vad (@ricky0123/vad-web 0.0.31, onnxruntime-web 1.31.1) -> {vad_dir()}")


# ---------- diagrams ----------
def diagrams_dir() -> Path:
    return VENDOR / "diagrams"


def diagrams_missing() -> list[str]:
    return _archives_missing(diagrams_dir(), DIAGRAM_ARCHIVES)


def fetch_diagrams() -> None:
    _fetch_archives(diagrams_dir(), DIAGRAM_ARCHIVES)
    print(f"  ok   diagrams (mermaid 12.3.0, KaTeX 0.19.1) -> {diagrams_dir()}")


# ---------- barcode ----------
def barcode_dir() -> Path:
    return VENDOR / "barcode"


def barcode_missing() -> list[str]:
    return _archives_missing(barcode_dir(), BARCODE_ARCHIVES)


def fetch_barcode() -> None:
    _fetch_archives(barcode_dir(), BARCODE_ARCHIVES)
    print(f"  ok   barcode (zxing-wasm 3.1.8 reader) -> {barcode_dir()}")


# ---------- font ----------
def font_dir() -> Path:
    return VENDOR / "font"


def font_missing() -> list[str]:
    return _archives_missing(font_dir(), FONT_ARCHIVES)


def fetch_font() -> None:
    _fetch_archives(font_dir(), FONT_ARCHIVES)
    print(f"  ok   font (Plus Jakarta Sans, @fontsource-variable 5.3.0) -> {font_dir()}")


# ---------- wakeword ----------
def wakeword_dir() -> Path:
    return MODELS / "openwakeword"


def wakeword_missing() -> list[str]:
    out = wakeword_dir()
    return [n for n, want in WAKEWORD_FILES.items() if not (out / n).is_file()]


def fetch_wakeword() -> None:
    out = wakeword_dir()
    for name, want in WAKEWORD_FILES.items():
        download(WAKEWORD_URL.format(file=name), want, out / name)
    print(f"  ok   wakeword (openWakeWord v0.5.1: hey_jarvis) -> {out}")


# ---------- cutout ----------
def cutout_path() -> Path:
    return MODELS / "rembg" / CUTOUT_FILE


def cutout_missing() -> list[str]:
    return [] if cutout_path().is_file() else [CUTOUT_FILE]


def fetch_cutout() -> None:
    download(CUTOUT_URL, CUTOUT_SHA256, cutout_path())
    print(f"  ok   cutout (IS-Net, isnet-general-use) -> {cutout_path()}")


# ---------- ocr ----------
def ocr_dir() -> Path:
    return MODELS / "ppocr"


def ocr_missing() -> list[str]:
    return [n for n in OCR_FILES if not (ocr_dir() / n).is_file()]


def fetch_ocr() -> None:
    for name, (repo, rev, file, want) in OCR_FILES.items():
        download(OCR_HF.format(repo=repo, rev=rev, file=file), want, ocr_dir() / name)
    print(f"  ok   ocr (PP-OCRv5 mobile det + latin rec) -> {ocr_dir()}")


# ---------- faces ----------
def faces_path() -> Path:
    return MODELS / "yunet" / FACES_FILE


def faces_missing() -> list[str]:
    return [] if faces_path().is_file() else [FACES_FILE]


def fetch_faces() -> None:
    download(FACES_URL, FACES_SHA256, faces_path())
    print(f"  ok   faces (YuNet 2023mar) -> {faces_path()}")


# ---------- injection ----------
def injection_dir() -> Path:
    return MODELS / "prompt-injection"


def injection_missing() -> list[str]:
    return [n for n in INJECTION_FILES if not (injection_dir() / n).is_file()]


def fetch_injection() -> None:
    for name, want in INJECTION_FILES.items():
        download(INJECTION_URL.format(file=name), want, injection_dir() / name)
    print(f"  ok   injection (deberta-v3-base-prompt-injection-v2) -> {injection_dir()}")


# ---------- diarize ----------
def diarize_dir() -> Path:
    return MODELS / "diarize"


def diarize_missing() -> list[str]:
    return [n for n in DIARIZE_FILES if not (diarize_dir() / n).is_file()]


def fetch_diarize() -> None:
    for name, (url, want) in DIARIZE_FILES.items():
        download(url, want, diarize_dir() / name)
    print(f"  ok   diarize (pyannote segmentation-3.0 + 3D-Speaker ERes2Net) -> {diarize_dir()}")


BUNDLES = {
    "pyodide": (fetch_pyodide, pyodide_missing),
    "vad": (fetch_vad, vad_missing),
    "diagrams": (fetch_diagrams, diagrams_missing),
    "wakeword": (fetch_wakeword, wakeword_missing),
    "cutout": (fetch_cutout, cutout_missing),
    "ocr": (fetch_ocr, ocr_missing),
    "faces": (fetch_faces, faces_missing),
    "injection": (fetch_injection, injection_missing),
    "diarize": (fetch_diarize, diarize_missing),
    "barcode": (fetch_barcode, barcode_missing),
    "font": (fetch_font, font_missing),
}


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    check = "--check" in args
    names = [a for a in args if a != "--check"] or list(BUNDLES)
    if unknown := [n for n in names if n not in BUNDLES]:
        print(f"unknown bundle {', '.join(unknown)}; there are: {', '.join(BUNDLES)}", file=sys.stderr)
        return 2
    failed = 0
    for name in names:
        fetch, missing = BUNDLES[name]
        if check:
            gone = missing()
            print(f"  {'MISSING' if gone else 'ok'} {name}" + (f": {', '.join(gone)}" if gone else ""))
            failed += bool(gone)
            continue
        try:
            fetch()
        except Exception as e:  # noqa: BLE001 - report every bundle, then fail
            print(f"  FAIL {name}: {e}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
