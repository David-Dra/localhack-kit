# Design guide

## 1. Why this exists

"AI slop" is the generic look AI-built interfaces fall into: purple gradients, glowing cards, too many borders,
dividers and shades, one word in italics, labels that repeat the obvious. This guide collects what good designers
teach about avoiding it, in one place, so every page of the kit follows rules instead of the taste of the day.

Four of the sources are 20-item lists. Section 3 has all four in full; the other sections pull from them.

It is ordered: **rules first, then inputs, then a method, then the kit's own design language.**

## 2. Core rules (the taste)

1. **Honest hierarchy.** One clear main thing per screen; size and position say what matters, not decoration.
   Show the actual product and make the main feature bigger.
2. **Group with space, not with boxes.** Spacing does the grouping. Borders around every container, dividers between
   every row and shadows everywhere are slop signs.
3. **One accent colour.** A calm base plus a single unexpected accent makes a design memorable; Bubblegum Pink
   `#FD91CC` on deep blue and white is the classic example. No piles of shades and opacities.
4. **One standout per page.** Only one big animated or interactive element on a page; everything else stays quiet.
5. **Specific words.** Headlines say exactly what the thing does; no filler badges, redundant labels, section
   numbers or eyebrows; one emphasised call to action.
6. **Consistency beats novelty.** One icon set, one type scale, one card style, one radius rule.
   Choose fonts and colours yourself; let AI make variants, not decisions.
7. **Motion only when it earns its keep.** It confirms, guides or shows a change; it is never decoration.
8. **"Expensive" comes from details, not effects.** The 20 details in list A are what Apple, Linear and Stripe do;
   none of them is a visual effect.
9. **Trends are not taste.** The 20 trends in section 6 are what AI tools copy from each other right now; using
   several at once is what makes a page look generated.

## 3. The four 20-item lists, in full

Some names in the sources were garbled ("unatallicize", "lure hash", "radium backgrounds"); the correct names are
used here. Where a reading is a best guess, it says so.

### A. 20 UI details for an "expensive" feel (Aidan Murphy, "niche edition", getting more niche)

| # | Detail | What it means |
|---|---|---|
| 1 | Skeleton loaders | Grey shapes of the coming content instead of a spinner |
| 2 | Optimistic updates | Show the result of a click at once; roll back if the server fails |
| 3 | Command menu | Ctrl/Cmd-K box to search and run any action |
| 4 | Shortcut hints | Show the key next to the action (copy, paste, duplicate, delete) |
| 5 | Undo toasts | "Message deleted · Undo" instead of an "are you sure?" dialog |
| 6 | Stale-while-revalidate | Show cached data immediately, refresh it in the background |
| 7 | Pre-rendering | Load the next page before the click |
| 8 | BlurHash placeholders | A blurred preview while an image loads |
| 9 | View transitions | Elements morph from one page to the next instead of a hard switch |
| 10 | Swipe-to-dismiss sheets | Bottom sheets you can flick down |
| 11 | Interruptible animations | A new click can redirect an animation that is still running |
| 12 | Predictive back | The back gesture previews the previous screen |
| 13 | Hit slop | Touch targets larger than the visible icon |
| 14 | Safe area insets | Nothing hides under the notch or home bar |
| 15 | One-time-code autofill | SMS codes fill in by themselves |
| 16 | Tabular numbers | Digits of equal width, so changing numbers don't jump |
| 17 | Balanced headlines | Headline lines of similar length (`text-wrap: balance`) |
| 18 | Continuous corners | Smooth (squircle-like) corners on icons and cards |
| 19 | Idempotency keys | A double click or retry never runs the same action twice |
| 20 | Safe triangle (Amazon menu) | Moving the mouse diagonally to a sub-menu doesn't close it |

### B. 20 ways to unslop AI designs (Charles Liu)

| # | Rule | # | Rule |
|---|---|---|---|
| 1 | Delete filler badges ("NEW", "GA →") | 11 | Add an accent colour |
| 2 | Drop redundant labels | 12 | Keep icons consistent |
| 3 | Un-italicize the random word in headers | 13 | Remove unnecessary embellishments |
| 4 | Monospace only where needed (code, ids) | 14 | Inner corner radius = outer radius − padding |
| 5 | Use a design system | 15 | Improve text contrast |
| 6 | Show the actual product | 16 | Wrap headline text properly |
| 7 | Enlarge the main feature | 17 | Align by eye, not just by pixel values |
| 8 | Group with spacing | 18 | Tabular numbers |
| 9 | Add specificity to the headline | 19 | Add loading states |
| 10 | Emphasise the call to action | 20 | Animate useful feedback |

### C. 20 AI design slop indicators (Charles Liu)

| # | Indicator | Fix |
|---|---|---|
| 1 | Tags and pills everywhere | Only where they filter or carry a status |
| 2 | Excessive italics | Plain text; emphasis once, if at all |
| 3 | Instrument Serif (the default "classy" AI font) | A font you chose for this product |
| 4 | Negative kerning on big headings | Normal letter spacing |
| 5 | Over-the-top detailed UI (every number, chart and badge on one screen) | Show what this screen is for; move the rest away |
| 6 | Over-using dividers | Spacing |
| 7 | Many colour shades and opacities | Base palette + one accent |
| 8 | Containers with borders around everything | At most one level of container |
| 9 | Overly detailed diagrams | Fewer boxes, real labels |
| 10 | Verbose or redundant text | One specific sentence |
| 11 | Code-style breadcrumbs (`~/app/settings`) | Plain navigation |
| 12 | Section numbering ("01 / Features") | Remove |
| 13 | Eyebrows (small caps label above every heading) | Remove; the heading is enough |
| 14 | Dithering | Only as a deliberate brand choice |
| 15 | ASCII images | Real images or none |
| 16 | Squircles as decoration | Use one radius rule (B14) |
| 17 | Excessive monospace | Body font (B4) |
| 18 | All-caps subtitles | Sentence case |
| 19 | Radial gradient backgrounds (best reading) | Flat or very subtle background |
| 20 | Periods at the end of titles | Drop them |

The list's own "good" example: strategy-led identity (naming, logo, type, colour, voice as one usable system),
editorial layouts, honest hierarchy, and motion used only when it earns its keep.

### D. 20 ways to make beautiful AI animations (Charles Liu)

| # | Rule | Value or note |
|---|---|---|
| 1 | Ease-out for entrances | not ease-in |
| 2 | Drop-downs fast | 150–250 ms (not 600 ms) |
| 3 | Stagger list rows | 30 ms between rows (not 200 ms) |
| 4 | Press feedback | scale to 0.97 for about 150 ms |
| 5 | Stretch moving knobs | about 12 %, area-preserving |
| 6 | Stagger as details settle | small parts land just after the main one |
| 7 | Arcs for object movement | a gentle arc (the example uses 32 px) instead of a straight line |
| 8 | Pulse to confirm success | one short pulse |
| 9 | Ease-in-out for moves | things moving across the screen |
| 10 | Popovers start at 0.95 | scale 0.95 → 1, never from 0 |
| 11 | Enter from the trigger | grow out of the button that opened it, not from the centre |
| 12 | Exit to the trigger | shrink back into it; don't fade into the centre |
| 13 | No bounce on everyday UI | no springy overshoot on menus and dialogs |
| 14 | Don't tween while held | while dragging, follow the finger directly |
| 15 | Exits shorter than entrances | about 20 % shorter |
| 16 | Overlap states | bring the new state in as the old one leaves |
| 17 | Masks for reveals and colour changes | (best reading) |
| 18 | Cross-fade icons with scale and blur | icon swaps, e.g. copy → check |
| 19 | Rubber-band past drag limits | resistance instead of a hard stop |
| 20 | Same layout id for shared elements | an element moving between two views is one element (Framer Motion `layoutId`) |

## 4. Unslop checklist for a screen

Go through a screen with this list. It condenses lists B and C; every "yes" gets the fix next to it.

| Sign | Fix |
|---|---|
| Italic, highlighted or monospace words sprinkled in text | Plain text; mono only for code and ids |
| Borders around every card, dividers between every row | Spacing; at most one level of container |
| Many shades, opacities, glows, radial gradients | Base palette + one accent |
| Eyebrows, all-caps subtitles, section numbers, periods in titles | Remove |
| Filler badges, tags and pills, labels repeating the content | Remove, or keep only where they filter or show status |
| Long, chatty text; vague headline | One specific sentence |
| Everything on one screen | One purpose per screen, main feature bigger |
| Code breadcrumbs, ASCII art, dithering, squircles, sparkle icons | Only as a deliberate choice |
| Mismatched corner radii | Inner radius = outer radius − padding |
| Several things animating at once | One standout; the rest is still |
| Big search bar taking a whole row | Small search with a Ctrl/Cmd-K hint opening quick actions |
| Long flat navigation | Group items with icons |
| Spinners, jumping numbers, missing states | Skeletons, tabular numbers, loading and empty states |
| Low-contrast grey text | Raise the contrast |

## 5. Typography, colour and motion

**Typography**
- One type scale with real size steps; the main feature is bigger.
- Pick fonts for the product. Instrument Serif and the Geist/Inter pairing are what AI tools reach for by default,
  so they read as generated unless chosen on purpose.
- No random italics, no all-caps subtitles, no negative kerning, balanced headline wrapping, tabular numbers.

**Colour**
- Base pairings (Niki Aroca): sky blue + white, midnight black + electric blue, deep blue + white.
- Exactly one accent (pink `#FD91CC` or orange) for the call to action and live states.
- Enough text contrast (B15).
- Glassmorphism (translucent cards over a wallpaper) gives a desktop-app feel, but only with readable, solid-enough
  surfaces; liquid glass is also on the trend list (section 6), so use it once, not everywhere.

**Motion**: list D, plus one card hover: a card you can click lifts by 5 px.

## 6. Trends to use sparingly (Charles Liu)

What AI tools copy from each other in 2026. Each is fine as a deliberate choice; several together look generated.

| | | | |
|---|---|---|---|
| Dithering | ASCII over video | Infinite canvases | Disco logos |
| Renaissance branding | Monet-style painted backgrounds (best reading) | Dark gradient heroes | Pixel loaders |
| Instrument Serif | The one italic word | Cream backgrounds | All-caps eyebrows |
| Pulsing live dots | Sparkle icons | Liquid glass | Three-icon feature cards |
| Decorative flow charts | Endless marquees | Squircles | Pretext text wrapping |

AJ adds the landing-page versions: bento grids, Geist/Inter pairings, terminal-style animations.

## 7. Inputs: start from proven pieces

- **Copy proven flows, don't invent screens.** Onboarding and paywall screens of big apps come out of millions of
  A/B tests; find them on Mobbin or Screen Design and assemble the winning versions with AI ("fast followers
  advantage", Ayo Omolewa).
- **Component libraries instead of components from scratch** (Griffin Wooldridge):
  - Foundations: shadcn/ui, Radix, Base UI (accessibility, keyboard, focus). Default shadcn has become an AI look
    of its own (same radius, grey and fonts): change radius, colours and type first; those three carry most of the
    personality.
  - Specialists: Sonner (toasts that stack properly), Vaul (drag-to-close drawers), cmdk (command menu that works
    with the keyboard), NumberFlow (numbers that tick instead of jump). Sonner and Vaul are by Emil Kowalski, whose
    "pick UI library" skill tells a coding agent which library to use for which component.
  - Finished design components: Magic UI, Aceternity UI, Beautiful UI (for AI interfaces: streaming text,
    approval cards).
  - Prefer libraries that copy their code into the project, so the agent can read and change it.
- **Animation libraries** instead of guessed animation code: Motion, Anime.js, Bklit UI, Kokonut UI (Kayvon
  Jafarzadeh).
- **Design skills and references for the agent** (Nelson): an Apple design skill (Human Interface Guidelines), a
  taste skill for intentional direction, the "Impeccable" skill to critique AI patterns, SF Symbols for native
  icons, Mobbin through MCP for real screens.

## 8. Workflow: how to get there with AI

1. **References first.** Collect screenshots of designs you like before prompting.
2. **Write the unslop skill**: sections 2–6 of this guide as rules and the checklist (section 4) as a review step,
   so every agent run starts from them.
3. **Choose the design system by hand**: fonts, colours, radius, spacing. Let AI generate variants to mix.
4. **Hill climbing** (Theo): generate, review, fix, repeat. Theo ran 30+ review rounds over 5 models in 18 hours;
   the result was a formula, not more tools. Use different models as reviewers, feed their critique back, stop when
   rounds stop improving. Magic Patterns turns screenshots into code to iterate on.
5. **Let the agent look at its own output** (Rui Fu): render the screen, have the agent critique the screenshot or
   frames against the checklist, and redo what scores low ("every frame at least 8 out of 10").
6. **Iterate one screen at a time** (Omar Farook): start from the generic version, then prompt for a real type
   scale, consistent cards, grouped hierarchy, one standout call to action, grouped navigation and a Cmd-K search.
7. **Review against the checklist** (section 4) before merging.

## 9. The same rules for video and motion graphics

Not for the kit's pages, but the same idea:

- **Video edits** (Michael Quoc Ly): TikTok-style captions, never italic words; hooks on no background, white or
  black; real screen recordings and images you downloaded yourself into a reference folder (never let the agent scrape
  them); images straight, no rounded corners, no white outlines, not animated; cut dead space over 0.1 s with plain
  cuts, no click transitions; motion animation only now and then, not the "kinetic" AI style.
- **Motion graphics** (Rui Fu): the agent writes code that paints each frame (Node, Playwright, FFmpeg); give it
  references and real assets, or it falls back to "all-caps centred text on a gradient"; use real spring physics
  and audio-driven timing locked to the beat; let it watch and grade its own frames and re-render the weak ones.

## 10. Design language: Modern Functional Minimalism

The look the kit uses. It follows the direction ChatGPT describes for its own generated interfaces (modern SaaS +
native app UI + editorial information design; references: macOS, Linear, Vercel, Swiss grid typography). OpenAI has
not published it as an official guide; this is the brief the kit works from.

**Principles**: modularity (independent, reusable components), hierarchy (type, spacing and contrast set priority),
restraint (little decoration, purposeful borders, limited colour), interactivity (controls do something; they are
not ornaments).

| Property | Direction | In the kit |
|---|---|---|
| Theme | Dark or light | The tokens in `web/themes.css`, picked with `<html data-theme="…">` (none = default: dark, yellow `--brand`, orange `--accent`; Settings and ⌘K list every theme); never per-page colours. Hard to read on a projector: `data-theme="contrast"`, not new tokens |
| Surfaces | Layered, subtle | Page `--canvas` → `.card` `--surface` → controls and tiles `--raised`; depth by contrast, not shadow |
| Borders | Thin, understated | `.card`: `1px solid var(--line)`; form fields `--line-hi`; focus is a 2px `--ring` outline (fields: their border) |
| Radius | Rounded, consistent | One radius for cards (`--radius`, 1rem); pills (9999px) for buttons, `.badge` and `.chip` |
| Typography | Clean sans-serif | Plus Jakarta Sans; large numbers weight 500 in `--fg-strong`, headings weight 500, regular text in `--fg`, metadata `.meta` 0.75rem in `--muted`; `font-variant-numeric: tabular-nums` on numbers |
| Colour | Neutral + semantic | A card's own colour, if any, only on its `.card-head .icon-chip`, so the page is not grey. Text, bars and badges stay neutral for normal and good news (chart marks in `--brand`); `--warn` = needs attention, `--danger` = broken: those two always mean "look here". `--accent` only for live states (recording, listening) |
| Icons | Minimal line icons | One set per page, in `--muted`, never as decoration |
| Motion | Purposeful feedback | Hover and press only: `a.card`, `button.card` and `.card.clickable` lift 5px, buttons scale to 0.97 on press; `prefers-reduced-motion` turns motion off (list D in section 3 for values) |
| Layout | Modular, responsive | `.layout` (sessions sidebar + `.wrap`), `.row` for a line of controls, grids that reflow when a card is hidden |

**Patterns**:
- **Card header row**: icon, title, then a status badge on the right ("over goal", "all done", "2 open").
- **Inline controls instead of separate screens**: a card opens its quick actions in place; the full page is one
  click further ("Open Settings →").
- **Lists with a muted left column** for times, line numbers or counts; a thin divider between sections.
- **One small red dot** for the one thing that is broken, rather than colouring a whole card.
- **Metadata** in small muted text ("Updated 23:05").
- **User control over the layout**: drag to reorder, X to hide, a "Hidden: … +" line to bring cards back; saved on
  the server, so the same on every device.

**Avoid**: gradients, strong drop shadows, decorative elements, more than one accent colour, oversized headings
everywhere, cards inside cards without a reason (sections 3 and 4 list the full slop signs).

Use this as the baseline for every page of the kit and for dashboards, architecture views and productivity screens;
a more expressive, editorial style is fine for infographics and presentations.

## 11. Sources

- **Aidan Murphy**: list A, 20 details from Apple, Linear, Stripe
- **Charles Liu**: list B (20 ways to unslop), list C (20 slop indicators, unslop workflow), list D (20 animation
  rules with values), 20 current AI design trends (section 6)
- **Niki Aroca**: one unexpected accent colour, colour pairings
- **AJ**: common vibe-coding tropes
- **Ayo Omolewa**: copy proven flows (Mobbin)
- **Griffin Wooldridge**: component libraries by tier, one-standout rule
- **Kayvon Jafarzadeh**: animation libraries to point an agent at
- **Nelson**: design skills, SF Symbols, Mobbin over MCP
- **Theo (t3.gg)**: hill climbing across models
- **Omar Farook**: step-by-step dashboard iteration with Fable 5.2
- **Rui Fu**: motion graphics engine, self-critique of frames
- **Michael Quoc Ly**: unslop rules for video edits
- **Arastoo**: glassmorphism dashboard examples
- **Max Johnson, Michael Ly**: production and compliance checklists
