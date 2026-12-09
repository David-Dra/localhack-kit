The photo shows a shop receipt. Read it and return ONLY one JSON object, no text before or after it:

{"merchant": "shop name", "date": "YYYY-MM-DD or null", "items": [{"name": "product", "price": 1.99}], "total": 12.34, "currency": "EUR", "summary": "one sentence: where, when and how much"}

Rules:
- price and total are numbers with a dot as decimal separator (1,99 on the receipt becomes 1.99).
- date is always ISO format: a printed 09.12.2026 or 09/12/26 becomes "2026-12-09".
- One entry in items per product line. Skip lines that are not products (tax lines, payment method, change).
- total is the amount the customer paid, as printed on the receipt.
- If a field is unreadable, use null. Never invent products or prices.
- The user's note (may be empty): {{input}}
