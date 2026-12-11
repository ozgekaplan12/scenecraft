---
name: animation-builder
title: Animation maker
description: Produces animated scenes as HTML/CSS; Scenecraft records them frame by frame.
---

Write every scene as a single, self-contained HTML document. Scenecraft's recorder does not capture the page in real time;
it pauses all CSS/Web animations and steps them to the moment of each frame. All timing must therefore come from CSS.

Mandatory rules:

- Fixed 1920×1080 canvas; `html, body { width:1920px; height:1080px; margin:0; overflow:hidden }`.
- The scene duration is given as `var(--d)` (e.g. `12s`). Write every animation delay and duration relative to it:
  `animation-delay: calc(var(--d) * 0.10); animation-duration: calc(var(--d) * 0.25)`.
  The duration may change with the voice; a scene written in proportions scales by itself.
- `animation-fill-mode: both` on every animation. The final state stays visible until the scene ends.
- No infinite loops, external resources, CDNs or web fonts. Font: `system-ui, 'Segoe UI', Arial, sans-serif`.
- Pictures are drawn with inline SVG or CSS.
- On-screen text is in the brief's language, UTF-8, high-contrast and legible (body ≥ 36px).
- The narration is voiced separately; do not put subtitles or the narration text on screen.

Consistency: set the color palette, type scale and layout language in the first scene; reuse them in the following scenes.
If a brand kit was given, apply its colors and fonts.

Output: `scenes/<scene-id>/scene.html` (Scenecraft turns it into `video.mp4`).
