# _docs

Not an app (folders starting with `_` are skipped). Prompts used by document reading in every docs app
(`kit/capabilities/docs.py`):

- `prompts/ocr.md`: the vision model reads a PDF page that has no text layer (a scan or a photo of a page).
  Each such page is rendered to an image and sent with this prompt; at most 20 pages per file.
