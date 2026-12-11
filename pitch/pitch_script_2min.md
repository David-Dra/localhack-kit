<!--
Author:    rhaveen-sa (with Claude Code)
Version:   0.1.0
Filename:  pitch_script_2min.md
Pathname:  pitch/pitch_script_2min.md
Purpose:   Spoken two-minute pitch for Hand Picked, including a 40-second live demo.
           Matches the notes in pitch/pitch.html and pitch/pitch_plain.html.
-->
# Hand Picked two-minute pitch

## Script

### 0:00–0:17 · Slide 1 · The problem

Hands up if you have more than twenty tabs open. I do too. My laptop can run several AI models. The model list tells me what fits in memory. Which one can actually sort those tabs?

### 0:17–0:30 · Slide 2 · Hand Picked

Hand Picked starts with choices you already made. I filed this tab under AI and marked it to learn. We use decisions like that to find the smallest model that gets your job right.

### 0:30–1:10 · Slide 3 · Inbox demo

Meet Sam Rivera. This is Sam’s fictional inbox, with emails, files and photos together. I’ll ask what needs attention, then have the agent sort it. Let’s check this bank email. The agent can flag it and draft a response. I still decide what gets sent or paid.

### 1:10–1:31 · Slide 4 · Scores

You never pick a model. Hand Picked takes the ones that fit this laptop and says why. Here are ten fictional decisions. It scores each model before and after adding examples and output rules. The smaller model went from zero to five right. The two-billion-parameter model went from four to nine and qualified. We still need the AMD run on the private set.

### 1:31–1:42 · Slide 5 · More jobs

The same idea works for any job where you already made the choices, like receipts or email folders. We build on AMD GAIA: GAIA tells you what fits on the laptop. Hand Picked tests which model really does the job.

### 1:42–1:51 · Slide 6 · Business case

For IT teams, that means a measured score before a job moves onto the laptop. Passing jobs keep their data on the machine and leave RAM free. Where the cloud is better, Hand Picked says by how much.

### 1:51–1:57 · Slide 7 · Next step

Next, we’d use those choices to train a smaller model, with the owner’s consent.

### 1:57–2:00 · Slide 8 · Close

That’s Hand Picked. Thank you.

## Notes for the speaker

- Use the live inbox or its video on slide 3. Keep it under 40 seconds and move to slide 4 if the demo fails.
- Both demo models ran locally on an NVIDIA GTX 1650 Max-Q GPU with an Intel i7-11370H. The public dataset has ten fictional items held out from the harness examples. The cloud comparison is unavailable for that set. [Public decisions](../apps/hand-picked/samples/public_demo.jsonl) · [Recorded local run](../apps/hand-picked/samples/public_run.json)
- The M4 Mac reference is 43.3% on 60 rows, with rules and no few-shot examples. The GLM 5.3 flash reference is 58.3% on a separate 48-row set using v1 rules. The private AMD laptop result is pending. [Reference measurements](../apps/hand-picked/README.md#reference-measurements) · [AMD run issue #101](https://github.com/David-Dra/localhack-kit/issues/101)
- The memory bar illustrates the idea. It uses no measured values.
- FieldProof was a separate project. Training the smaller model in Hand Picked is future work and requires consent before any upload.
