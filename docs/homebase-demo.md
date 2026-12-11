# Homebase: the 2-minute demo

Homebase (`apps/homebase`, issue #93): one private inbox (emails, documents, phone photos) on a Ryzen AI PC. A local
agent (GAIA backend via Lemonade) routes each request to a tool group and calls the tool. Nothing is sent or paid:
replies are drafts, payments are QR codes, bookings are calendar files. NPU runs the always-on agent, the iGPU does
vision and embedding bursts, the CPU does OCR. The offline guard is on.

## Script

### 0:00-0:10 Hook (real speed)
Show: the taskbar, click Wi-Fi **off**, then the Homebase page with the offline badge.
Voice: "My whole inbox, my papers, my phone photos. Wi-Fi is off. Everything you see runs on this laptop."
Prompt: `What needs me today?` → `daily_briefing` (email + calendar + tasks groups light up).

### 0:10-1:35 Beats (recorded at real speed, played at x4)
Keep the tool wall in frame: each tool tile lights up as it is called. One beat ≈ 3 s on screen.

| # | Prompt (type exactly) | Expected tools | Show |
|---|----------------------|----------------|------|
| 1 | `Process my inbox` | `process_inbox` → `check_email`, `tasks_from_inbox` | sorted inbox, 3 new tasks |
| 2 | `Anything suspicious in there?` | `check_email`, `quarantine_email` | phishing mail moved to quarantine, reason shown |
| 3 | `Find the email from the landlord about the heating` | `search_email` | the mail opens |
| 4 | `Reply that Tuesday morning works` | `draft_reply` | draft with a "not sent" badge |
| 5 | `When am I free next week for 1 hour?` | `find_free_slots` | three slots |
| 6 | `Book the dentist in the first slot` | `book_appointment` | `.ics` in the calendar, nothing sent |
| 7 | `Remind me to bring the insurance card` | `add_reminder` | reminder on the day |
| 8 | `Read the invoice in this email` | `extract_invoice` | amount, IBAN, due date as fields |
| 9 | `Make a payment QR for it` | `payment_qr` | EPC QR code, "not paid" badge |
| 10 | `Which subscriptions am I paying for?` | `find_subscriptions` | list with monthly total |
| 11 | `Compare the two electricity offers` | `compare_offers` | table, cheaper one marked |
| 12 | `Cancel the gym` | `draft_cancellation` | letter draft with the notice date |
| 13 | `File this PDF` | `file_document` | moved to Documents/Insurance |
| 14 | `What deadlines are in my documents?` | `find_deadlines` | dated list |
| 15 | `Black out my bank details before I share this` | `redact` | redacted PDF preview |
| 16 | `Fill the school registration form from my data` | `fill_form` | filled form, gaps highlighted |
| 17 | `Save the sender as a contact` | `contact_from_email` | contact card |
| 18 | `Put my Lisbon trip in the calendar` | `add_trip_to_calendar` | flight + hotel events |
| 19 | (drop a photo of a letter) `What does this say?` | `read_photo_text` | OCR text next to the photo |
| 20 | `Keep it as a document` | `photo_to_document` | cleaned PDF in Documents |
| 21 | `Which warranties run out this year?` | `warranties` | list with dates |
| 22 | `Can I still return the headphones?` | `return_windows` | "yes, until …" |
| 23 | `Make a calendar for Mum's antibiotics, 3 times a day for 7 days` | `medication_ics` | 21 events |
| 24 | `Translate the letter from the tax office` | `translate` | side-by-side text |
| 25 | `Explain it like I'm 12` | `explain_simply` | five short lines |

### 1:35-1:55 Hardware panel (real speed)
Show: the hardware panel (or Task Manager with NPU + GPU graphs) while re-running beat 19.
Voice: "The agent that picks the tools lives on the NPU: always on, a few watts. Reading photos and searching
documents are short bursts on the iGPU. OCR runs on the CPU. No cloud, no account."

### 1:55-2:00 Close
Show: Wi-Fi still off, the tool wall fully lit. Text: "Homebase. Your inbox, on your machine."

## Q&A prep

1. **Why local?** Emails, IDs, bank details and medical letters are the most private data people have. Here they never
   leave the machine, it works offline and costs nothing per request.
2. **What runs on the NPU?** The agent model that reads the request, picks the tool group and writes the tool call. It
   runs all the time, so it goes on the most power-efficient unit. Vision and embeddings burst on the iGPU, OCR on the CPU.
3. **What if the model picks the wrong tool?** Routing first narrows ~40 tools to one group of 2-5, so the choice is
   small. Every action is reversible: drafts, QR codes, `.ics` files, nothing sent or paid. The tool wall shows every
   call, and the benchmark (`apps/_bench/suite.yaml`, `tool-inbox-*`) measures tool choice per model.
4. **Privacy?** Offline guard on (no outbound sockets), no telemetry, files stay in the app folder, `redact` before sharing.
5. **Is there cloud routing?** Optional and off. `--online` exists for web tools only; the demo runs with Wi-Fi off.
6. **What does GAIA do?** It is the agent backend: Lemonade serves the models on NPU/iGPU, GAIA runs the tool loop.
7. **How do I add a tool?** Write a typed Python function with a docstring in `apps/homebase/tools.py`, add it to a
   group; the schema comes from the signature. A test fakes Lemonade.
8. **Which models?** The ones in the machine's profile (`profiles/*.yaml`), pulled ahead of time; nothing downloads at runtime.
9. **How fast is it?** Show the real-speed beats: tool choice in about a second on the NPU; the x4 is only for the video.
10. **Does it send email or pay?** No. It drafts and prepares; a human presses send or scans the QR in their bank app.

## Pre-recording checklist

- [ ] Ryzen AI laptop on mains power, performance mode, notifications off, screen 1920x1080.
- [ ] `lemonade config` shows `max_loaded_models=2` (else `lemonade config set max_loaded_models=2`), so the agent
      model and the vision model stay loaded together.
- [ ] Demo data loaded (inbox, documents, photos); the phishing mail and the gym contract are in place.
- [ ] Warm-up: run beats 1, 8 and 19 once so every model is loaded before recording.
- [ ] `.venv/bin/python -m kit.smoke` prints all PASS.
- [ ] Wi-Fi off, offline badge visible; hardware panel / Task Manager NPU graph visible.
- [ ] Record each section separately; speed up 0:10-1:35 to x4 in the edit.
