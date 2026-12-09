Look at the photo and decide what it shows: a receipt, a whiteboard or handwritten notes, the inside of a fridge, or something else.

Return ONLY one JSON object, no text before or after it, in this shape:

{"type": "receipt | whiteboard | fridge | other", "summary": "one sentence describing what matters in the photo", "items": [{"name": "...", "detail": "..."}]}

- items: the important things you can see (products with prices, written points, food items with amounts, or objects).
- Use the exact text you can read in the photo. If something is unreadable, leave it out.
- The user's note (may be empty): {{input}}
