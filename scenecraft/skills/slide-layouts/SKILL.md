---
name: slide-layouts
title: Slide layouts
description: In slide deck mode, writes each scene as a slide (layout, title, bullet points); the app draws the visuals.
---

In slide deck mode you do not write HTML. Every scene is a slide: give only the content in the schema's fields, and the
app draws the slide itself with a consistent design.

Layouts (`layout`) and their required fields:

- `title` — opening/section slide: `title`, optional `caption` (subtitle). Usually the first and last slide.
- `bullets` — bullet list: `title` + `points` (at most 7, each a single short sentence/phrase).
- `two_column` — two columns (comparison, before/after): `title` + `points` (left) + `points_b` (right).
- `big_number` — a single striking figure: `title` (context), `number` (e.g. "42%", "3x", "10 min"), `caption` (what it means).
- `image_caption` — image + caption: `title`, `caption`, `image` (the name of an image file the user uploaded).
  Never invent an image that was not uploaded; if no image was uploaded, do not use this layout.

Rules:

- Keep on-screen text short (at most ~35 words per slide); details stay in `narration`. Do not put the narration on screen.
- Vary the layouts; do not repeat the same layout back to back. Flow: intro (`title`) → main points → closing.
- In `visual`, describe in one sentence what the slide shows; `duration` is the approximate length of the narration.
- The scene type is always `animated`.

Optional look fields (only when they really help; leave them out for a plain look):

- `effect`: `fade-up`, `pop`, `typewriter` (text elements enter one after another) or `kenburns` (the image slowly zooms in). `none` = no effect.
- `transition`: the transition into this scene — `fade`, `slide`, `zoom`, `wipe`. The top-level `default_transition` is the default for all scenes.
- `media`: `{clip, start, mode}` — adds a video the user uploaded as `background` or `inset` (corner window).
  Only use the names of uploaded videos.
