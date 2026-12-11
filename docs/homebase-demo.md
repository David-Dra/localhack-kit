# Homebase: the 2-minute demo

Homebase (`apps/homebase`, issue #93): one private inbox (emails, documents, phone photos) on a Ryzen AI PC. A local
agent (GAIA backend via Lemonade) routes each request to a tool group and calls the tool. Nothing is sent or paid:
replies are drafts, payments are QR codes, bookings are calendar files. NPU runs the always-on agent, the iGPU does
vision and embedding bursts, the CPU does OCR. The offline guard is on.

## Script

The page is `web/homebase.html`: an ask box, the inbox timeline with action cards, and the tool wall
("N tools used · 0 bytes to the cloud"). **▶ Demo reel** runs the 25 prompts of `apps/homebase/demo.yaml` in this
order; the table below is that list. 114 tools in 18 groups: for each prompt the router first picks 1-3 groups, then
the agent picks the tools inside them.

### 0:00-0:10 Hook (real speed)
Show: the taskbar, click Wi-Fi **off**, then the Homebase page.
Voice: "My whole inbox, my papers, my phone photos. Wi-Fi is off. Everything you see runs on this laptop."
Prompt: beat 1, `What needs my attention today?` → `daily_briefing`.

### 0:10-1:35 Beats 2-25 (▶ Demo reel, recorded at real speed, played at x4)
Keep the tool wall in frame: each tool tile lights up as it is called. One beat ≈ 3 s on screen.

| # | Prompt (as in demo.yaml) | Group: expected tools | Show |
|---|--------------------------|-----------------------|------|
| 1 | `What needs my attention today?` | tasks: `daily_briefing` | briefing in the timeline |
| 2 | `Process my inbox.` | intake: `process_inbox` | inbox sorted into action cards |
| 3 | `Summarise the thread with my landlord about the rent.` | email: `thread` | short thread summary |
| 4 | `Draft a polite reply to the landlord saying I will pay on Friday.` | email: `draft_reply` | draft, nothing sent |
| 5 | `Book a dentist check-up next week in the morning.` | calendar: `book_appointment` | `.ics` event, nothing sent |
| 6 | `When am I free next week for one hour?` | calendar: `find_free_slots` | free slots |
| 7 | `Make a payment QR for the electricity invoice.` | money: `extract_invoice`, `payment_qr` | amount, IBAN, due date + QR, nothing paid |
| 8 | `Which subscriptions renew soon, and what do they cost per year?` | money: `find_subscriptions` | list with yearly cost |
| 9 | `Compare the two home insurance offers.` | money: `compare_offers` | comparison, cheaper one named |
| 10 | `When can I cancel my rental contract?` | documents: `find_deadlines` | notice date |
| 11 | `Redact my November payslip so I can send it to the landlord.` | documents: `redact` | redacted copy |
| 12 | `Fill in the rental application form with my details.` | forms: `fill_form` | filled form, gaps listed |
| 13 | `Save Jonas's contact details from his email.` | people: `contact_from_email` | contact card |
| 14 | `Put my Lisbon trip in the calendar.` | travel: `add_trip_to_calendar` | trip events |
| 15 | `Make a packing list for Lisbon, 11 nights.` | travel: `packing_list` | packing list |
| 16 | `Make a to-do list from my unread emails.` | tasks: `tasks_from_inbox` | to-dos |
| 17 | `Is the mail from my bank real?` | security: `check_email` | verdict with reasons |
| 18 | `Read the parking fine photo and tell me what to pay by when.` | photos + car: `read_photo_text`, `parking_fine` | amount and deadline from the photo |
| 19 | `Which warranties and return windows are running out?` | home: `warranties`, `return_windows` | dated list |
| 20 | `Draft a cancellation letter for my gym membership.` | home: `draft_cancellation` | letter draft |
| 21 | `Explain the letter from the tax office simply.` | language: `explain_simply` | a few plain lines |
| 22 | `Which check-ups are due, and what family events are coming up?` | health: `appointments_due`, `family_events` | due check-ups + events |
| 23 | `Unsubscribe me from newsletters.` | email: `draft_unsubscribe` | unsubscribe drafts |
| 24 | `Add milk, eggs and coffee to my shopping list.` | shopping: `add_to_list` | shopping list |
| 25 | `Write a note with ideas for Mia's birthday present.` | notes: `write_note` | saved note |

### 1:35-1:55 Hardware panel (real speed)
Show: Task Manager with NPU + GPU graphs while re-running beat 18.
Voice: "The agent that picks the tools lives on the NPU: always on, a few watts. Reading photos and searching
documents are short bursts on the iGPU. OCR runs on the CPU. No cloud, no account."

### 1:55-2:00 Close
Show: Wi-Fi still off, the tool wall with its "N tools used · 0 bytes to the cloud" line. Text: "Homebase. Your
inbox, on your machine."

## GAIA routing view (`web/routing.html`)

One request read left to right: the prompt, the **AMD GAIA agent** (the model and device it runs on), the 18 skill
groups it picks 1-3 from, the tools it calls inside them (numbered, with what does the work: vision model, OCR,
injection classifier or plain code), the answer. Lemonade's model router sits under the agent and shows which model
it would pick for the request. The agent label comes from the run itself (`data.backend`): "AMD GAIA agent", or "tool
loop (GAIA off)" when the plain loop answered. Nothing on the page is mocked:

- **Route it** runs the request live through `/api/router/explain` and `/api/apps/homebase/run`.
- **Recorded requests / ▶ Play all** replay real runs from `apps/homebase/demo-recording.json`, made with
  `scripts/homebase_record_demo.py`: the 100 requests of `demo-all.yaml`, each a chain of 3-5 tool calls across up
  to 3 skill groups, every tool at least once. Only the animation
  is paced for watching; the answer shows the real time.
- Click a skill group to open its tools. Keys ← → step through the recording; `routing.html?run=7` opens request 7,
  `?play` plays them all.

## Q&A prep

1. **Why local?** Emails, IDs, bank details and medical letters are the most private data people have. Here they never
   leave the machine, it works offline and costs nothing per request.
2. **What runs on the NPU?** The agent model that reads the request, picks the tool group and writes the tool call. It
   runs all the time, so it goes on the most power-efficient unit. Vision and embeddings burst on the iGPU, OCR on the CPU.
3. **What if the model picks the wrong tool?** Routing first narrows 114 tools in 18 groups to 1-3 groups, so the
   choice is small. Every action is reversible: drafts, QR codes, `.ics` files, nothing sent or paid. The tool wall shows every
   call, and the benchmark (`apps/_bench/suite.yaml`, `tool-inbox-*`) measures tool choice per model.
4. **Privacy?** Offline guard on (no outbound sockets), no telemetry, files stay in the app folder, `redact` before sharing.
5. **Is there cloud routing?** Optional and off. `--online` exists for web tools only; the demo runs with Wi-Fi off.
6. **What does GAIA do?** It is the agent backend: Lemonade serves the models on NPU/iGPU, GAIA runs the tool loop.
7. **How do I add a tool?** Write a typed Python function with a docstring in a group file under
   `apps/homebase/skills/`; the schema comes from the signature. A test fakes Lemonade.
8. **Which models?** The ones in the machine's profile (`profiles/*.yaml`), pulled ahead of time; nothing downloads at runtime.
9. **How fast is it?** Show the real-speed beats: tool choice in about a second on the NPU; the x4 is only for the video.
10. **Does it send email or pay?** No. It drafts and prepares; a human presses send or scans the QR in their bank app.

## Pre-recording checklist

- [ ] Ryzen AI laptop on mains power, performance mode, notifications off, screen 1920x1080.
- [ ] `lemonade config` shows `max_loaded_models=2` (else `lemonade config set max_loaded_models=2`), so the agent
      model and the vision model stay loaded together.
- [ ] Demo data loaded (inbox, documents, photos); see `samples/README.md`.
- [ ] Warm-up: run beats 1, 7 and 18 once so every model is loaded before recording.
- [ ] `.venv/bin/python -m kit.smoke` prints all PASS.
- [ ] Wi-Fi off; Task Manager NPU graph visible.
- [ ] Record each section separately; speed up 0:10-1:35 to x4 in the edit.

## Live check (Qwen3-4B, Mac)

`.venv/bin/python scripts/homebase_check.py` (Lemonade running, mac profile, chat `Qwen3-4B-Instruct-2507-GGUF`),
2026-12-11. `--route-only` runs just the routing step; without it every prompt is a full agent run.

Routing (`--route-only`, prompts/_route.md unchanged): **12/12** prompts got the expected group, about 10-30 s per
routing call on this Mac (Lemonade was shared with other runs).

| # | Prompt | Expected group / tool | Routed groups |
|---|--------|-----------------------|---------------|
| 1 | `What needs my attention today?` | tasks / `daily_briefing` | tasks, email, health |
| 2 | `Process my inbox` | intake / `process_inbox` | intake, email, tasks |
| 3 | `Book a dentist check-up next week in the morning` | calendar / `book_appointment` | health, calendar |
| 4 | `When am I free next week for 1 hour?` | calendar / `find_free_slots` | calendar, tasks |
| 5 | `Make a payment QR for the electricity invoice` | money / `payment_qr` | money |
| 6 | `Is the mail from my bank real?` | security / `check_email` | security, email |
| 7 | `Put my Lisbon trip in the calendar` | travel / `add_trip_to_calendar` | travel, calendar |
| 8 | `Which subscriptions renew soon?` | money / `find_subscriptions` | money |
| 9 | `Unsubscribe me from newsletters` | email / `draft_unsubscribe` | email, money |
| 10 | `Save Jonas's contact details from his email` | people / `contact_from_email` | people, email |
| 11 | `When can I cancel my rental contract?` | documents / `find_deadlines` | intake, documents, calendar |
| 12 | `Explain the letter from the tax office simply` | language / `explain_simply` | language |

Full agent runs (before the fixes on this branch): tools **2/4**.

| # | Prompt | Tools called | s | Answer (start) |
|---|--------|--------------|---|----------------|
| 1 | `What needs my attention today?` | ✗ inbox_overview, list_unread, read_email ×10 | 44 | Stopped after 12 steps without a final answer. |
| 5 | `Make a payment QR for the electricity invoice` | ✗ extract_invoice (guessed `docs/electricity_invoice.txt`) | 9 | I see that the invoice file `docs/electricity_invoice.txt` doesn't exist in the system. Could you please confirm… |
| 7 | `Put my Lisbon trip in the calendar` | ✓ find_bookings, add_trip_to_calendar | 19 | I attempted to add your Lisbon trip to the calendar by checking for booking confirmations, but the email "07-hotel-booking" does not contain a dated h… |
| 9 | `Unsubscribe me from newsletters` | ✓ find_newsletters, draft_unsubscribe ×3 | 27 | I've prepared unsubscribe actions for all three newsletters: - Urban Threads: Unsubscribe draft created (saved to outbox/drafts/unsubscribe-12-newslet… |

Fixes: `daily_briefing`'s docstring says to call it once for "what needs me today" (it already covers the inbox);
`extract_invoice`/`payment_qr` (money `_resolve`) answer a wrong file name with the files that share a word with it
("did you mean: 05-electricity-invoice"); system.md rule 2: start with the tool whose name matches the request.
Open: case 7's hotel mail has no date the parser reads, so only the flight lands in the calendar.

After the fixes (same prompts that missed): tools **2/2**, so 4/4 over the four full runs.

| # | Prompt | Tools called | s | Answer (start) |
|---|--------|--------------|---|----------------|
| 1 | `What needs my attention today?` | ✓ daily_briefing | 15 | `{ "name": "list_unread", "arguments": {} }` (the model wrote a tool call as text instead of an answer) |
| 5 | `Make a payment QR for the electricity invoice` | ✓ extract_invoice ×2, payment_qr | 27 | **Item**: Electricity invoice (from email `05-electricity-invoice`) **Prepared**: A payment QR code named `outbox/pay-brightwater-energy-gmbh-74.36.pn… |

Still open: the 8 other prompts have only had the routing check, not a full run; case 1's text-as-tool-call answer.
