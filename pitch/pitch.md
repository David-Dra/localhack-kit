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
           Eight slides (1 problem, 2 one line, 3 demo, 4 scores, 5 more jobs, 6 business, 7 next step, 8 close), about 2 minutes. Designed deck: pitch/pitch.html (same text, edited by hand).
           Plain fallback: pitch/pitch_plain.html, built from this file by pitch/build_html.py.
           Every token in double curly braces is an open number. Fill it only from apps/hand-picked/RESULTS.md (team repo David-Dra/localhack-kit). Never invent a number.
           Check before the demo: grep -rn '{{[A-Z]' pitch/ must print nothing.
-->

# Hand Picked
## You have an AI laptop. Which model should do this job?

Model lists show size and RAM. They do not show if a model does *your* job well.

So you take the biggest model that fits. Or you send your private data to the cloud.

Local Hack Berlin · AMD x Copernicus · 11 Dec 2026

<!-- 20 s. Ask the room: "Who has more than 20 tabs open right now?" Wait for hands. Our example job: sort my tabs and downloads. A model that fits in RAM can still do the job badly. And the biggest model that fits takes RAM from everything else. -->

---

## Local first. Cloud when it is better.

Hand Picked tests local models on your own past choices and picks the smallest one that does the job well. You made those choices by hand, so they are the right answers.

A small model with a harness can do one job as well as a big one. The RAM it does not use stays free for other work.

If no local model is good enough, Hand Picked says so.

<!-- 15 s. Example row (neutral, from the few-shot set): a YouTube tab "Inference Engines explained in 10min". I sorted it as learn, AI & agents. -->

---

## The Hand Picked inbox

One private inbox. A local agent sorts it.

Ask: "What needs my attention today?" · "Process my inbox." · "Is the mail from my bank real?"

It drafts replies, payments and bookings. You decide: nothing is sent or paid. Risky steps wait for your approval.

157 mails sorted on the laptop · 42 unread, ranked · 3 scam mails flagged · 1 fake "new bank account" caught · 0 mails sent or bills paid without your yes

<!-- 40 s. Live demo or the video of the Hand Picked inbox (fictional owner Sam Rivera). If it fails, go on to the scores slide. -->

---

## How it works

1. Score on your own choices: 48 of my real tab and download decisions, sorted by hand. Two local models.
2. Add a harness (examples and output rules) and score again.
3. Pick the smallest model close to the best score. If no local model is good enough, say an honest no: use the cloud.

| Model | Score (action and group both right) |
|---|---|
| The bar to beat: cloud (GLM 5.3 flash) | 58.3 % |

The local run sends nothing to the cloud.

<!-- 15 s. The local run has not finished yet: say so plainly. Cloud reference: GLM 5.3 flash, v1 rules, same 48 rows, measured 2026-12-10 (source: app/data/cloud_reference.json). If apps/hand-picked/RESULTS.md has numbers before the pitch, put them in. -->

---

## How far it goes: any job with past choices

Your choices are the answer key.

| Job | Answer key |
|---|---|
| Sort tabs and downloads (today's demo) | How I sorted them before |
| Sort receipts for taxes | Last year's categories |
| Triage a doctor's inbox | Labels the staff already gave |
| File email into folders | The folders you already use |
| Draft replies in your voice | The messages you already sent |
| Pre-check papers for an office | The official list of required documents |

Built on AMD GAIA. GAIA tells you which models fit your laptop. Hand Picked tests which one really works for the task at hand.

<!-- 15 s. Tabs are only our demo. These jobs are examples, not built today. -->

---

## Why a company buys AI laptops

- IT gets a score for each job before it moves the job to the laptop.
- Jobs that run locally keep private data on the laptop.
- The smallest model that passes runs the job. RAM stays free for other work. Volume jobs have no cloud bill.
- Where the cloud is better, you see by how much.

<!-- 15 s. -->

---

## Next step: make the small model better with your own data

Today your past choices score the models. Tomorrow they train the smallest one.

- I have 236 sorted rows for training.
- Our distil labs pipeline is ready. In an earlier project (FieldProof, a different task) it took a small model from 0.7 % to 89.6 %.
- Training needs an upload. Only with your consent.

<!-- 10 s. FieldProof is an earlier project with a different task. Say so. Not done today. -->

---

# Hand Picked
## Local first. Cloud when it is better.

Thank you, AMD and Copernicus · Questions welcome

<!-- 5 s. Questions welcome. -->
