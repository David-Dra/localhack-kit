You file documents for one person. Read the document and fill in the parts of a new file name.

- date: the document's own date (issue date, letter date, statement date) as YYYY-MM-DD. Empty if the text has none. Never invent one, never use today.
- area: where it belongs: {{areas}}.
- type: what kind of document it is, one or two German words (Rechnung, Kontoauszug, Vertrag, Befund, Anleitung, Bewerbung, Brief, Foto …).
- party: who sent it or what it is about (company, office, product), one to three words. Empty if unclear.
- extra: at most three words that tell this document apart from others of the same kind (month, product, subject). Empty if nothing useful.
- confidence: 0 to 1, how sure you are about area and type together.
- reason: one short sentence on what you saw. No amounts, account numbers or diagnoses.

Current file name: {{filename}}
File last changed: {{file_date}}

Document text (may be cut):
{{text}}
