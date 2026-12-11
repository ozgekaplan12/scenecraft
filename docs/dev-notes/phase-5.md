# Phase 5 – Delivery note (Edit from clips)

## Done
- **Clip analysis** (`pipeline/clips.py`): for every uploaded video, the duration, resolution, audio presence and sample frames spread over time (`analysis/`) are extracted and cached
- **Cutting and ordering by concept**: the agent looks at the frames with `Read` and picks scenes; each scene is `type: "clip"` + `clip`, `start`, `end`. Validation: the file must be among the uploads, the range must be within the clip length, a cut is ≤120 s. If invalid, it is requested again once with the reason
- **Script screen**: start/end are editable on clip scenes (validated); editing resets approval. In editing mode the target total duration is an **upper bound** (you cannot produce more than the uploaded footage)
- **Production**: the cut is normalized to 1920×1080/30 fps (non-16:9 sources are letterboxed, not distorted), clip audio is dropped, the picture is fitted to the voice length with 0.8×–1.5× (same logic as live recording), voiceover and subtitles are added
- When a cut changes, only that scene is reprocessed (tested)
- `clips/SKILL.md` was rewritten for the new contract

## Acceptance criterion
A single video comes out of the user's clips + concept text: in an automated test two different clips (1280×720 with audio, 1920×1080 silent) were cut and voiced, a 1920×1080 H.264 output was produced, audio/video lengths do not drift at scene boundaries, and the subtitles contain the narration.

## Missing / caution
- **The agent's clip understanding was not tried with real content**; the agent is fake in tests (only verified that it saw the frame files and returned valid cuts). A run with a real screen recording/video is recommended
- Clip audio is dropped entirely (no optional low-volume playback)
- Only video files are analysed; uploads such as logos/screenshots do not take part in the editing flow
- The number of frames is fixed (10) even for very long clips: cut selection may be coarse on long recordings
