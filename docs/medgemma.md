# MedGemma 2 (optional medical model)

Google's MedGemma 2 E4B (Dec 2026, built on Gemma 4) is a 4.5B-effective-parameter model tuned on medical text and
images. It runs in Lemonade with llama.cpp (Metal on a Mac, the Radeon iGPU on a Ryzen AI laptop; there is no NPU
build). It isn't in any profile by default: it's 5.7 GB and Lemonade doesn't list it, so `lemonade pull` needs the
checkpoint spelled out.

## Install (before the event, needs internet once)
```bash
lemonade pull user.MedGemma-2-E4B-it-GGUF \
  --checkpoint main unsloth/medgemma-2-E4B-it-GGUF:UD-Q4_K_XL \
  --checkpoint mmproj unsloth/medgemma-2-E4B-it-GGUF:mmproj-F16.gguf \
  --recipe llamacpp --label chat --label vision
# Lemonade's automatic context size gave it only ~1.6K tokens on a 16 GB Mac, too small for first-aid's
# reference. Fix it once:
lemonade load user.MedGemma-2-E4B-it-GGUF --ctx-size 16384 --save-options
```
Then pick **MedGemma-2-E4B-it-GGUF** in a session's **Model** list, or call an app with
`{"model": "user.MedGemma-2-E4B-it-GGUF"}`. To make it an app's default, add to its `app.yaml`:
`models: {chat: user.MedGemma-2-E4B-it-GGUF}`.

Thinking is on by default in MedGemma 2. The kit switches it off for every model (`LOCALHACK_THINKING=1` turns it
back on): with thinking, a 4-line answer took 30 s; without it, 2.5 s.

## Measured on this kit (MacBook Air M4, 16 GB, Dec 2026)
| | Qwen3-4B-Instruct-2507 | MedGemma 2 E4B |
|---|---|---|
| Speed (decode) | ~28.6 tok/s | ~22.4 tok/s |
| 8 clinical multiple-choice questions (DKA, SIADH, dabigatran reversal, Graves', croup, inferior STEMI, anaphylaxis, lithium + thiazide) | 7/8: named andexanet for dabigatran and called it a factor-Xa inhibitor | 8/8 |
| first-aid app, 6 questions (CAG, ~5.5K-token reference) | all cited, refusals correct | all cited, refusals correct, more steps per answer |
| first-aid: confused, shivering hypothermia | "Call emergency services" first, correct steps | **no emergency call, and "move them to shade or a cool place"** (heat-stroke advice) |

Eight questions are a spot check, not a benchmark. Google's published numbers for the E4B (vs MedGemma 1.5 4B):
MedQA 82.3 (69.1), MedMCQA 63.8 (59.8), PubMedQA 78.6 (67.6), MIMIC-CXR macro F1 86.3 (89.5).

**Decision:** first-aid keeps Qwen3-4B. Its users are laypeople in an emergency, and there the cost of a wrong step
is high; MedGemma's extra medical knowledge didn't make it follow the bundled protocol more faithfully.
MedGemma fits better where clinical knowledge matters and a professional reads the answer: explaining a lab result or
a discharge letter, drafting questions for a doctor, describing a medical image for a clinician.

## What it can do
- Text, images (chest X-ray, dermatology, pathology, ophthalmology were in its training) and, for the E4B only, audio.
  128K context.
- The kit only uses text and images; audio input to MedGemma isn't wired up.

## Limits (from the model card and Unsloth's page)
- Google: not intended to directly inform clinical diagnosis or patient management; outputs need independent
  verification. Unsloth: "Not for clinical use". Use under the Health AI Developer Foundations terms.
- 4B-class: it mixes up protocols (see hypothermia above) and does date/number arithmetic badly.
- Always keep a human professional and the grounded reference between its output and a patient.

## Sources
- https://developers.google.com/health-ai-developer-foundations/medgemma (model cards, terms)
- https://unsloth.ai/docs/models/medgemma-2
- https://huggingface.co/unsloth/medgemma-2-E4B-it-GGUF
