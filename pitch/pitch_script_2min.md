<!--
Author:    rhaveen-sa (with Claude Code)
Version:   0.1.0
Filename:  pitch_script_2min.md
Pathname:  pitch/pitch_script_2min.md
Purpose:   Spoken 2 minute pitch for Hand Picked, the 40 s demo included (about 190 spoken words).
           Goes with pitch/pitch.html. Facts from docs/HANDOFF.md, docs/HANDOVER.md, app/data/cloud_reference.json.
           Every token in double curly braces is an open number. Fill it only from docs/RESULTS.md. Never invent a number.
-->
# Hand Picked: 2 minute pitch

## Script

**0:00 Hook and problem** (slide 1)
Hands up if you have more than 20 tabs open. Me too.
You have a new AI laptop. Which local model should sort them?
Model lists show size and RAM. They do not show if a model does your job well.
So you take the biggest model that fits. It eats your memory.

**0:20 What we built** (slide 2)
Hand Picked. Local first. Cloud when it is better.
It tests local models on your own past choices and picks the smallest one that does the job well.
Today we show it on your inbox.

**0:35 Live demo** (slide 3, about 40 s)
This is the Hand Picked inbox. 157 mails, 42 unread.
"What needs my attention today?" ... "Process my inbox." ... "Is the mail from my bank real?"
It sorts, checks and drafts. Nothing is sent or paid until I say yes.

**1:15 Scores** (slide 4)
We score two models: Qwen3.5-0.8B, the small one, and Qwen3.5-4B, five times bigger.
Each one is scored on 48 of my own sorting decisions.
The cloud scores 58.3 percent on the same rows. That is the bar a small local model has to reach.

**1:30 How far it goes** (slides 5 and 6)
Tabs are only our demo. Any job with past choices works: receipts for taxes, a doctor's inbox, email folders, replies in your own voice.
Built on AMD GAIA: GAIA tells you which models fit your laptop. Hand Picked tests which one really works for the task at hand.
For a company: a score for each job, data on the laptop and no cloud bill for volume jobs.

**1:45 Next step and close** (slides 7 and 8)
Next, we train that small model on your own choices.
Hand Picked. Local first. Cloud when it is better. Thank you.

## Notes for the speaker
- Total time is fixed at 2 minutes, the demo included. Spoken text is about 190 words in 80 s. Keep the demo at 40 s or less.
- Slide 3 is the live inbox demo (or its video). Fictional demo data, owner Sam Rivera.
- If the demo fails, skip to slide 4.
- If apps/hand-picked/RESULTS.md has local scores before the pitch, add them to slide 4 and say them.
- The cloud number (58.3 %) is GLM 5.3 flash with v1 rules, on the same 48 rows, measured on 10 Dec (source: app/data/cloud_reference.json). A v2 prompt scored 77.1 %, but those rules were written after reading the test errors, so it is optimistic. Say that if someone asks.
- The memory bar is a diagram, not a measurement. If asked, say so.
- Local scores are not in yet. Do not say a local number unless apps/hand-picked/RESULTS.md has it.
- Do not say "runs on the NPU" unless RESULTS.md shows it.
- If someone asks about training: it needs an upload to distil labs, only with consent. FieldProof (an earlier project, a different task) went from 0.7 % to 89.6 %. Not done today.
