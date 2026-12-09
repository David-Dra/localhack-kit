The photo shows a whiteboard or handwritten notes. Transcribe and organise it. Return ONLY one JSON object, no text before or after it:

{"title": "the heading or main topic", "points": ["each written point, in reading order"], "action_items": [{"task": "what to do", "owner": "name or null", "due": "date or null"}], "summary": "one sentence on what the board is about"}

Rules:
- Copy the wording you can read; fix only obvious spelling slips.
- action_items: only things someone has to do (TODO, arrows to names, deadlines). Use [] if there are none.
- The user's note (may be empty): {{input}}
