# Hackathon day

Six hours, 12:00–18:00, teams of 4. The topic arrives on the day. Everything below assumes setup was done **before**
the event (README, "Setup"): models pulled, `python -m kit.smoke` all PASS on every laptop.

## Timeboxes
| Time | Goal |
|------|------|
| 12:00 | Kickoff (checklist below). Everyone runs `python -m kit.smoke`. |
| **12:30** | **Idea locked.** Issues written, owners filled in. |
| **15:00** | **Demo path works** end to end on one machine, even if ugly. |
| **17:00** | **Feature freeze.** Only fixes, prompts and polish after this. |
| **17:30** | **Rehearse** the demo twice, on the demo machine, with Wi-Fi off (warm-up and what to point at: [demo.md](demo.md)). |
| 18:00 | Demo. |

## Kickoff checklist (12:00–12:30)
1. **Lead creates and pins the board** (once):
   ```bash
   gh label create board --color FBCA04 --description "Team message board"
   gh issue create --label board --title "Team board" --body "Team message board. Post format and rules: AGENTS.md"
   gh issue pin <number>
   ```
   (or on GitHub: New issue → "Team board" template, then pin it). Everyone checks: `tools/board whoami`.
2. **Fill the owner table** in `AGENTS.md` (Area | GitHub login | Folders). One person per `apps/<name>/` or
   capability. Commit it to `main` right away.
3. **The lead's coding agent turns the idea into issues**: give the topic and the idea to one agent session and
   ask it to split the work into GitHub issues using `.github/ISSUE_TEMPLATE/task.md` (goal, folders,
   done-check, suggested agent), sized for about an hour each.
4. **People take issues in their own folders**: claim on the board
   (`tools/board post "[Lena's agent] claimed #12 (apps/snap-sort)"`), branch `<issue#>-<slug>` from fresh `main`.

## New app in 5 minutes
```bash
cp -r apps/_template apps/my-app          # folder name = app name (no leading "_")
# edit apps/my-app/app.yaml: title, description, entry (chat|docs|vision|voice|agent|imagegen), ui
# edit apps/my-app/prompts/system.md: the prompt; {{input}} is what the user typed
.venv/bin/python -m kit --app my-app      # open http://127.0.0.1:8000
```
- The root URL opens the Workspace, with Inbox, Miso, Routing, Apps, Playground, Explorer, Performance, Benchmark, and Settings in one responsive page. `--app` selects the app shown in Apps.
- Prompts reload on every request: edit and press Send again, no restart.
- Compare two prompts or two models on the same input: `http://127.0.0.1:8000/playground.html`.
- Agent app: copy `apps/desk-agent/tools.py` as a start; every function in `TOOLS` becomes a tool
  (type hints + docstring = the tool's schema).
- Try the template itself before copying: `python -m kit --app _template`.

## Demo checklist (17:00–17:30)
- [ ] **Ryzen profile** on the demo laptop: `python -m kit.smoke --profile ryzen` all PASS, then
      `python -m kit --profile ryzen --app <ours>`. Check the NPU models answer (Lemonade's web UI shows the
      loaded model and device).
- [ ] **Offline test**: Wi-Fi off, restart the app, run the whole demo path. Nothing may need internet.
- [ ] **Warm up**: run every demo step once right before presenting, so the models are loaded (the first call
      to a model can take 10–30 s).
- [ ] **Mac fallback**: if the Ryzen profile isn't proven by 17:00, demo from the Mac
      (`python -m kit --profile mac --app <ours>`). Decide at 17:00, not at 17:55.
- [ ] Browser zoom so the back row can read it; dark/light toggle top right.
- [ ] One person presents, one drives the laptop. Know who says what.
