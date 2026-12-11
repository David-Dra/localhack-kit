---
marp: true
theme: default
paginate: true
title: Hand Picked. Local first. Cloud when it is better.
---
<!--
Author:    rhaveen-sa (with Claude Code)
Version:   0.1.0
Filename:  pitch.md
Pathname:  pitch/pitch.md
Purpose:   Text source for the Hand Picked pitch deck (Local Hack Berlin, AMD x Copernicus, 2026-12-11).
           Eight slides (1 problem, 2 one line, 3 demo video, 4 scores, 5 more jobs, 6 business, 7 next step, 8 close), 2 minutes. Designed deck: pitch/pitch.html (same text, edited by hand).
           Plain fallback: pitch/pitch_plain.html, built from this file by pitch/build_html.py.
           Score sources: apps/hand-picked/README.md and samples/cloud_reference.json in David-Dra/localhack-kit.
-->

# Hand Picked
## You have an AI laptop. Which model should do this job?

Model lists show size and RAM. They do not show if a model does *your* job well.

So you take the biggest model that fits. Or you send your private data to the cloud.

Local Hack Berlin · AMD x Copernicus · 11 Dec 2026

<!-- 0:00–0:17. Hands up if you have more than twenty tabs open. I do too. My laptop can run several AI models. The model list tells me what fits in memory. Which one can actually sort those tabs? -->

---

## Local first. Cloud when it is better.

Hand Picked tests local models on your own past choices and picks the smallest one that does the job well. You made those choices by hand, so they are the right answers.

A small model with a harness can do one job as well as a big one. The RAM it does not use stays free for other work.

If no local model is good enough, Hand Picked says so.

<!-- 0:17–0:30. Hand Picked starts with choices you already made. I filed this tab under AI and marked it to learn. We use decisions like that to find the smallest model that gets your job right. -->

---

## Live demo: the Hand Picked inbox

One private inbox. A local agent sorts it.

Ask: "What needs my attention today?" · "Process my inbox." · "Is the mail from my bank real?"

It drafts replies, payments and bookings. You decide: nothing is sent or paid. Risky steps wait for your approval.

Demo inbox: 157 fictional mails, 42 unread. Emails, documents and phone photos in one place.

<!-- 0:30–1:10. Meet Sam Rivera. This is Sam’s fictional inbox, with emails, files and photos together. I’ll ask what needs attention, then have the agent sort it. Let’s check this bank email. The agent can flag it and draft a response. I still decide what gets sent or paid. -->

---

## What changed with a harness?

Ten public fictional decisions. A row passes when the action and group both match.

| Model | Raw | With harness |
|---|---:|---:|
| Qwen3-0.6B | 0% | 50% |
| Qwen3.5-2B | 40% | 90% |

Qwen3.5-2B qualified. Both ran locally on an NVIDIA GTX 1650 Max-Q GPU.

Historical runs used separate sets. M4 Mac, 43.3% on 60 decisions. GLM cloud, 58.3% on 48 decisions. The AMD private comparison is pending.

<!-- 1:10–1:31. Here are ten fictional decisions. We score each model before and after adding examples and output rules. The smaller model went from zero to five right. The two-billion-parameter model went from four to nine and qualified. We still need the AMD run on the private set. -->

---

## How far it goes

Your past choices become the answer key.

| Job | Example answer key |
|---|---|
| Sort tabs and downloads | How you filed them before |
| Sort receipts for taxes | Last year’s categories |
| Triage a doctor’s inbox | Labels staff already gave |
| File email into folders | Folders you already use |
| Draft replies in your voice | Messages you already sent |
| Pre-check paperwork | Official requirements |

AMD GAIA’s Hardware Advisor shows which models fit. Hand Picked tests which ones work for the job.

<!-- 1:31–1:42. The same idea could work for receipts or email filing. AMD GAIA tells you what fits on the laptop. Hand Picked tests which model can handle the job. -->

---

## Why a company buys AI laptops

- IT gets a score for each job before it moves the job to the laptop.
- Jobs that run locally keep private data on the laptop.
- Teams can choose a smaller model when it meets the quality threshold.
- A cloud comparison uses the same labelled decisions.

<!-- 1:42–1:51. For IT teams, that means a measured score before a job moves onto the laptop. Passing jobs can keep their data on the machine. -->

---

## Next step: make the small model better with your own data

Today your past choices score the models. Tomorrow they train the smallest one.

- I have 236 sorted rows for training.
- Our distil labs pipeline is ready. In an earlier project (FieldProof, a different task) it took a small model from 0.7 % to 89.6 %.
- Training needs an upload. Only with your consent.

<!-- 1:51–1:57. Next, we’d use those choices to train a smaller model, with the owner’s consent. -->

---

# Hand Picked
## Local first. Cloud when it is better.

Thank you, AMD and Copernicus · Questions welcome

<!-- 1:57–2:00. That’s Hand Picked. Thank you. -->
