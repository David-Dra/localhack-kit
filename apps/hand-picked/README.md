# Hand Picked: Homebase's trust check (in progress)

**Local first. Cloud when it is better.**

Homebase acts on your inbox with a local agent. Hand Picked answers the question before that: **may the local model act alone on this kind of item?**

Your own hand-made choices are the right answers. Hand Picked scores local models on them, improves the best one with a harness, and picks the winner. It says honestly when the cloud is better. Item types where the model matches you go to Homebase's agent; the rest go to your approval.

GAIA's Hardware Advisor picks a model by RAM. Hand Picked picks by measured results on your own data.

Demo data today: Rhaveen's own tab and download sorting (real, scrubbed). The same scorer works on Homebase's `_classify` types once the user has labelled past items (#102).

No `app.yaml` yet, so the kit does not list this folder as an app.

## Tasks
| Issue | Task | Files |
|---|---|---|
| #98 | This folder: data, prompts, handover | `apps/hand-picked/` |
| #99 | Scorer and harness | `kit/capabilities/handpicked.py`, `tests/test_handpicked.py` |
| #100 | One-screen page | `web/handpicked.html`, `kit/server.py` |
| #101 | NPU check and real run on the AMD laptop | `apps/hand-picked/RESULTS.md` |
| #102 | Trust check in Homebase (stretch) | `apps/homebase/` |

#99 and #100 can run in parallel. #101 needs #99.

## Demo flow (one screen)
1. Job: "Sort my tabs, downloads and Claude sessions" (16 of the 48 rows are Claude sessions).
2. Read-only hardware check: chip, RAM, NPU yes, no or unknown.
3. Score 2 local models (Qwen3.5-0.8B-GGUF, Qwen3.5-4B-GGUF) with the raw prompt.
4. Harness: rules, 10 few-shot rows, JSON schema, validator, one retry. Score again.
5. Table: model, raw score, harness score, s/item, tokens/s, device, RAM.
6. Verdict: the winner, or "Cloud is better here by N points".

## Files
| File | What |
|---|---|
| `samples/test.jsonl` | 48 rows of Rhaveen's real tab and download decisions, scrubbed. **Not in git.** Ask Rhaveen. 12 personal rows were removed. |
| `samples/fewshot.jsonl` | 10 neutral rows from the train set, never from the test set. |
| `samples/cloud_reference.json` | Cloud scores on the same 48 rows, measured 2026-12-10. No cloud call needed. |
| `prompts/_raw.md` | Baseline prompt: one line, no rules. |
| `prompts/_harness.md` | Full sorting rules for the harness. |

Row format: chat messages. User content has `App`, `Title`, `Host` or `File type`, and `Allowed groups`. Answer: `{"action": ..., "group": ...}`. Actions: `finish`, `learn`, `reference`, `archive`, `quarantine_candidate`.

## Known numbers (check your run against these)
| Model | Rows | Action | Group | Both | Speed |
|---|---|---|---|---|---|
| Qwen3.5-4B Q4_K_M, rules, no few-shot (M4 Mac, 2026-12-10) | 60 | 61.7% | 61.7% | 43.3% | 0.82 s/item, 3144 MB peak RSS |
| Cloud GLM 5.3 flash, v1 rules | 48 | 79.2% | 72.9% | 58.3% | |
| Cloud GLM 5.3 flash, v2 rules (optimistic) | 48 | 83.3% | 85.4% | 77.1% | |

## Verdict rule (proposal)
- Winner = local model with the highest harness "both" score.
- "Local is good enough" if the winner scores at least the cloud "both" (58.3%) minus 5 points. Else "Cloud is better here by N points".
- Show the cloud score as "measured 2026-12-10", in normal text size.

## Rules
- Every number on screen and in the pitch comes from a real run, written to `RESULTS.md`.
- Fail closed: if a check cannot run, show "unknown", never "yes".
- Keep a recorded run as the demo fallback. No model downloads during the demo.

## Open questions
- Does the NPU work on the team's AMD Ubuntu laptop (FastFlowLM via Lemonade)?
- Can `samples/test.jsonl` go into git? (Rhaveen)
