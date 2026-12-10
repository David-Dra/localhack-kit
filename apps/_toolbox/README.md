# _toolbox

Not an app (folders starting with `_` are skipped). Its prompts are used when the 🛠 Tools switch is on for any app
(`kit/toolbox.py`): `tools.md` is added to the app's own system prompt, `_context.md` fills `{{context}}` in docs
prompts, where passages come from the `search_documents` tool instead.
