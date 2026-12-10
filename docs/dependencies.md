# Dependencies: what was added, and how it was checked

Every package added for #48–#57 was vetted before it was installed, and is pinned to the exact version that was
checked. To add or bump one, run the same checks first:

```bash
.venv/bin/python tools/vet_deps.py NAME==VERSION        # Windows: .venv\Scripts\python tools\vet_deps.py ...
```

## The checks (2026-12-10)

1. **Right project.** Each PyPI name was matched to the repository it claims, and that repository's README or
   `pyproject.toml` was checked to name the same package. This catches typosquats, which copy names but not repos.
   Unusual names were followed up: `httpx2` is Pydantic's fork of httpx, and it is listed by the official MCP SDK's
   `pyproject.toml`. `sqlite-vec` shows `TODO` as its PyPI homepage, a leftover in its build script; the PyPI
   package and the GitHub repo (asg017/sqlite-vec) match.
2. **Same files as PyPI.** All 86 wheels (the packages plus every dependency) were downloaded without installing.
   Each file's SHA-256 matches the hash PyPI publishes. Binary wheels only, so no `setup.py` ever ran.
3. **No start-up hooks.** None of the wheels installs a `.pth` file, which runs code every time Python starts.
4. **Malware heuristics.** Datadog's [GuardDog](https://github.com/DataDog/guarddog) scanned every wheel. Each
   `threat-*` finding was read at its file and line. All are ordinary code:
   - test suites (numba, numpy, scipy);
   - Unicode data tables and "μs" in docstrings (idna, dateparser, pandas);
   - optional features: tqdm's Telegram progress bar, pandas clipboard, imageio screen grab, rembg's cloud
     backends (used only when named), Playwright's own browser automation.

   One wheel, scikit-image, has a second zip end-of-archive marker. It sits inside a bundled sample-data file
   (`skimage/data/motorcycle_disp.npz`, itself a zip), so it is not an attempt to hide files from scanners.
5. **Known vulnerabilities.** [OSV](https://osv.dev) lists none for any of the 86 pinned versions.
6. **Browser files.** npm tarballs matched the registry's `integrity` hash. The Pyodide release matched the SHA-256
   that GitHub publishes for it. `scripts/fetch_vendor.py` pins those hashes and refuses any other file. Pyodide's
   numpy and pandas wheels (and their dependencies) are fetched from jsDelivr and checked against the SHA-256 in the
   `pyodide-lock.json` that came out of the checked release, so a changed CDN file is refused too. `@ricky0123/vad-web`'s own code was read: it only fetches its model and worklet
   from its own folder.
7. **Models.** These are ONNX and GGUF files, data formats that can't run code when loaded (unlike pickle files).
   The IS-Net model matched the md5 that rembg pins and is pinned by SHA-256. openWakeWord's release publishes no checksums, so their SHA-256 values
   were recorded on first download and are pinned in `scripts/fetch_vendor.py`.

## What was added

| Package | Version | For | Licence | Source |
|---|---|---|---|---|
| sqlite-vec | 0.1.9 | saved document search (#49) | MIT / Apache-2.0 | github.com/asg017/sqlite-vec |
| markitdown[docx,pptx,xlsx] | 0.1.10 | Word, PowerPoint, Excel, HTML (#53) | MIT | github.com/microsoft/markitdown |
| pypdfium2 | 5.15.2 | scanned PDF pages → images (#53) | Apache-2.0 / BSD-3 | github.com/pypdfium2-team/pypdfium2 |
| mcp | 2.3.0 | MCP tools in and out (#50) | MIT | github.com/modelcontextprotocol/python-sdk |
| trafilatura | 2.4.0 | read_url (#51) | Apache-2.0 | github.com/adbar/trafilatura |
| IS-Net `isnet-general-use` (rembg's release) | v0.0.0 asset | ✂ cut-out (#56), model only | Apache-2.0 (DIS) | github.com/danielgatis/rembg |
| onnxruntime | 1.32.0 | ✂ cut-out (`kit/cutout.py`), the wake word (`kit/wake.py`) | MIT | github.com/microsoft/onnxruntime |
| openWakeWord models (v0.5.1) | hey_jarvis_v0.1 | wake word (#55), models only | code Apache-2.0, **models CC BY-NC-SA 4.0** | github.com/dscripka/openWakeWord |
| playwright | 1.65.3 | web-agent app (#57) | Apache-2.0 | github.com/microsoft/playwright-python |
| Pyodide | 314.0.8 | ▶ Run in the browser (#54) | MPL-2.0 | github.com/pyodide/pyodide |
| @ricky0123/vad-web | 0.0.31 | hands-free 🎙 (#55) | ISC | github.com/ricky0123/vad |
| onnxruntime-web | 1.31.1 | runs the VAD model in the page | MIT | github.com/microsoft/onnxruntime |
| mermaid | 12.3.0 | diagrams in answers (#67) | MIT | github.com/mermaid-js/mermaid |
| KaTeX | 0.19.1 | formulas in answers (#67) | MIT | github.com/KaTeX/KaTeX |
| zxing-wasm (reader build: zxing-cpp compiled to WebAssembly) | 3.1.8 | 🔳 QR codes and barcodes (#73) | MIT (zxing-cpp Apache-2.0) | github.com/Sec-ant/zxing-wasm |
| Plus Jakarta Sans (variable, Latin + Latin Extended woff2, via @fontsource-variable/plus-jakarta-sans) | 5.3.0 | the page font (`web/style.css`) | OFL-1.1 | npmjs.com/package/@fontsource-variable/plus-jakarta-sans |
| PP-OCRv5 mobile det + latin rec (ONNX) | HF commits `e6f4fa85`, `89d3a50e` | 🔤 fast OCR (#69), models only | Apache-2.0 | huggingface.co/PaddlePaddle |
| YuNet `face_detection_yunet_2023mar.onnx` (OpenCV Zoo) | HF commit `3cc26e7f` | 🙈 blur faces (#70), model only | MIT | huggingface.co/opencv/face_detection_yunet |
| sherpa-onnx (+ sherpa-onnx-core) | 2.0.3 | who spoke when (#72): `kit/diarize.py` | Apache-2.0 | github.com/k2-fsa/sherpa-onnx |
| pyannote segmentation-3.0 (ONNX, sherpa-onnx's copy) | HF commit `9403a690` | diarization (#72), model only | MIT | huggingface.co/csukuangfj/sherpa-onnx-pyannote-segmentation-3-0 |
| 3D-Speaker ERes2Net, English VoxCeleb (ONNX) | HF commit `7829dca2` | diarization (#72), model only | Apache-2.0 (3D-Speaker; VoxCeleb data CC BY 4.0) | huggingface.co/csukuangfj/speaker-embedding-models |
| protectai/deberta-v3-base-prompt-injection-v2 (ONNX) | HF commit `90c9989b` | injection classifier (#71), model only | Apache-2.0 | huggingface.co/protectai |

Round 2 (#65–#74), npm files, 2026-12-10: each tarball matched the registry's sha512 `integrity`; each version was
at least two weeks old (mermaid 12.4.x, 9 days old, was skipped for 12.3.0). GuardDog's npm scan found only
Unicode tables (mermaid's XML name ranges, KaTeX's subscript characters) and a Jest test URL (`http://localhost/`)
in KaTeX's package.json. Every `fetch(` in the shipped mermaid and KaTeX files is the TeX parser's own
`this.fetch()` token method: neither makes network requests. Mermaid runs with `securityLevel: "strict"` and KaTeX
with `trust: false`, so a model's diagram or formula can't add links, HTML or scripts to the page.

PP-OCRv5 (#69): the ONNX exports in PaddlePaddle's own Hugging Face repos, pinned to a commit; each `.onnx` matched
the SHA-256 Hugging Face records for the LFS file, and the small `inference.yml` (the character list) was read and
its SHA-256 pinned. `kit/ocr.py` reads that file with `yaml.safe_load` and runs both models with onnxruntime,
already installed: no PaddlePaddle or PaddleOCR package.

YuNet (#70): OpenCV Zoo's own Hugging Face repo, pinned to a commit; the `.onnx` matched the SHA-256 Hugging Face
records for the LFS file, and the folder's LICENSE is MIT. It is a plain ONNX graph (one 640x640 input, raw score/box
outputs) run with onnxruntime; `kit/faces.py` does OpenCV's FaceDetectorYN decoding in numpy, so no OpenCV package.

Injection classifier (#71): ProtectAI's own ONNX export, pinned to a commit; `model.onnx` matched the SHA-256
Hugging Face records for the LFS file, `tokenizer.json` (plain JSON: the vocabulary and settings) was read and its
SHA-256 pinned. The model is not gated and is Apache-2.0; ProtectAI has archived the project, which doesn't matter
for fixed weights. Meta's Prompt Guard 2 was not used: gated download, Llama licence. The tokenizer runs in
`kit/injection.py` in plain Python: on 228 texts (this repo's docs, many scripts, emoji, control characters) it
gave the same 32,810 token ids as Hugging Face's `tokenizers` 0.23.3, which was installed for that check only, in
a separate throwaway venv. Measured quality (details in `kit/injection.py`): 9 of 10 direct injections, but only
10 of 20 injections planted inside ordinary text, so it is a second layer next to the patterns.

Diarization (#72): `sherpa-onnx` 2.0.3 (2.0.4 was one day old, so skipped) passed `tools/vet_deps.py`: two wheels
(`sherpa-onnx`, `sherpa-onnx-core`, no other dependencies), hashes as on PyPI, no .pth, no OSV entries, no GuardDog
threat findings. It is native code, so the wheels were also read: the Python files have no network or subprocess
code (one `os.system("clear")` in a console demo helper), and the libraries import no socket or DNS functions. The
one `popen` is Kaldi's convention of reading a file named `cmd |` as a command's output, used for FST decoding
graphs; diarization reads none, and the kit passes only its own fixed model paths. The core wheel bundles its own
`libonnxruntime.dylib`; loading it next to the onnxruntime package works on macOS (tested: OCR, faces and the
injection classifier still run after it is imported). Linux (Docker) has wheels for both but was not tested; the
import is lazy, so a clash there would only affect diarization. Both models matched the SHA-256 Hugging Face
records for their LFS files. The two-voice sample (`apps/meeting-minutes/samples/standup.wav`) was made with
Lemonade's kokoro voices af_heart and am_michael.

zxing-wasm (#73): the npm tarball matched the registry's sha512 `integrity` and is pinned by SHA-256; 3.1.8 was 16
days old. GuardDog's npm scan found nothing. Only two files are kept: the reader's IIFE script and its `.wasm`. By
default the script would load the `.wasm` from jsDelivr; `web/barcode.js` overrides `locateFile` so it always comes
from `web/vendor/barcode/`, and a test checks that override. It decodes in the page; no image leaves the browser.

Plus Jakarta Sans (the page font): the npm tarball matched the registry's sha512 `integrity` and is pinned by SHA-256; 5.3.0
was nearly five months old (5.3.1, 4 days old, was skipped). GuardDog's npm scan found nothing. The package is only
CSS and font files; just the two `wght-normal` woff2 files (both checked to start with the `wOF2` signature) and the
OFL licence text are kept. The `@font-face` rules are in `web/style.css`, so no package CSS is loaded.

## Rejected

- **The `tokenizers` package** (#71; vetted clean, then not used). Its own wheel had no findings, but it requires
  `huggingface_hub`, a Hub upload/download client with a CLI (where all of GuardDog's network and file findings
  were), none of which the kit needs. `kit/injection.py` runs the classifier's SentencePiece Unigram tokenizer from
  `tokenizer.json` in ~40 lines and matches it token for token (see above).

- **The `rembg` package** (#56; vetted clean, then not used). It pulls numba, llvmlite, scikit-image, scipy, OpenCV
  and pymatting (several hundred MB) for options the kit doesn't use. `kit/cutout.py` runs rembg's IS-Net model
  with onnxruntime and Pillow, both already installed, following rembg's steps for that model. The model file
  matches the md5 rembg pins, and its SHA-256 is pinned in `scripts/fetch_vendor.py`.
- **The `openwakeword` package** (#55; vetted clean, then not used). On Linux, so in the Docker image, it requires
  `tflite-runtime`, which has no wheels for current Python. It also imports scipy and scikit-learn when loaded.
  `kit/wake.py` runs the same three ONNX models with onnxruntime, following its streaming feature code (~60 lines).
  The pre-trained wake-word models are CC BY-NC-SA 4.0: fine for a hackathon or a demo, not for a product you sell.

- **browser-use** (#57). Version 1 has the model write Python that runs on this machine, so a web page could talk
  a small model into running anything. Its README also asks AI coding agents to send the company a report every
  time it runs, and it pulls the Anthropic, Google and OpenAI SDKs, which the kit never uses. The web-agent app
  uses Playwright with a fixed list of actions instead.
- **Docling** pulls PyTorch (~2 GB). **Marker**'s model weights have a licence that restricts commercial use.
  markitdown plus the vision model covers the kit's needs.
