# pwedit

A free short-form video editor that runs on your own computer, made to be driven by an AI agent (Claude Code, Codex,
Cursor, Gemini CLI) or used by hand from a terminal. It takes a raw talking video and returns finished shorts for every
platform. Nothing is uploaded and there are no credits, watermark or account.

What it does with one recording:

- **Edits on the transcript, not on volume.** It closes long pauses, removes filler sounds (um, uh, eh, mmm) and drops
  abandoned takes when the speaker restarts a sentence. Cut points are set on the waveform, so no word gets clipped.
  English and Spanish fillers are built in.
- **Finds the clips** in a long recording: it ranks 20-60 s moments that open on a hook and end on a full sentence.
- **Captions word by word in 8 styles.** Bold pop, brand-colour box, karaoke, neon glow, one-word impact, clean
  two-line, headline bar and wide caps. Lines break at sentences and commas and are balanced, and you choose the
  emphasis words.
- **Keeps the face in frame** when reframing to 9:16, 4:5 or 1:1. Face tracking handles scene cuts, several faces
  and shots with no face. You can also choose centre, blurred background or plain scale.
- **Adds the finish:**
  - a hook title on the first seconds;
  - jump-cut and punch-in zooms, with an optional whoosh;
  - B-roll cutaways;
  - your logo and brand colours;
  - a progress bar;
  - background music that ducks under the voice.
- **Fixes the sound.** It uses click-free cuts, a rumble filter and gentle compression, then two-pass loudness to
  -14 LUFS.
- **Renders one file per platform**, with captions, hook and logo kept clear of each app's buttons. TikTok, Instagram
  Reels, YouTube Shorts, Facebook Reels, LinkedIn 4:5, square 1:1 and YouTube 16:9 all come from the same edit.
- **Contact sheet for every output.** Each file gets a sheet that shades the app's own buttons in red, so you (or the
  agent) can check the frame before posting.

## Install

You need ffmpeg (with libass, which the usual builds include) and Python 3.9 or later.

```
git clone https://github.com/Perufitlife/pwedit
cd pwedit
python -m pip install -r requirements.txt
python pwedit.py doctor
```

`doctor` checks everything and ends in `READY`. The first transcription downloads a speech model of about 460 MB and
runs on the CPU.

## Use

```
python pwedit.py transcribe talk.mp4 work            # words.json with word timings
python pwedit.py clips work                           # long recording: best moments
python pwedit.py plan talk.mp4 work                   # cuts: pauses, fillers, retakes -> plan.json
python pwedit.py render edit.json --preview           # half size, fast
python pwedit.py render edit.json                     # every platform + a contact sheet each
```

A minimal `edit.json`:

```json
{
  "source": "talk.mp4",
  "platforms": ["tiktok", "reels", "shorts", "linkedin"],
  "captions": { "preset": "bold", "emphasis": ["free"] },
  "hook": { "text": "Stop posting at 9 AM" },
  "zoom": "both"
}
```

Every option is in the [`edit-video` skill](https://github.com/Perufitlife/postwire-skills/tree/main/skills/edit-video):
captions, hook, reframe, zoom, B-roll, music, progress bar and brand file. `python pwedit.py presets` lists the caption
styles and platforms.

## With an AI agent

Install the `edit-video` skill (part of the [PostWire skills](https://github.com/Perufitlife/postwire-skills)) and ask:
"edit this video and post it". The agent runs pwedit, checks the contact sheets, and can publish each file to its
network through [PostWire](https://postwire.io), with a native caption per network. Editing never needs PostWire.

## Licence

- Code: MIT-0.
- Fonts in `fonts/`: SIL Open Font License 1.1 (`fonts/OFL.txt`).
- Face model in `models/`: YuNet from the OpenCV Model Zoo, MIT (`models/LICENSE-YuNet.txt`).
