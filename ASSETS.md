# Assets: origin and licences

> ABEL herself has no art: her orb is drawn by code (`avatar/src/orb.rs`). The pictures listed here belong to
> the project's first form, Mr. Kiri. They are no longer on the main branch: `assets/` and the tool that cut
> sprite strips from videos are in the tag `kiri-v1`.

Every asset the project used or that was derived from one. The concept art (`assets/concept/`) is source
material kept outside the repository; it is listed because the faces and sprites were made from it.

| Asset | Tool / model | Date | Terms | Changes |
|---|---|---|---|---|
| `assets/concept/mr-kiri-v1-kling.png` | Kling AI (text-to-image) | 2026-11-24 | Free plan; public use allowed (confirmed by me) | None (has KlingAI watermark) |
| `assets/concept/mr-kiri-v1-model-sheet.mp4` | Kling AI (image-to-video, Prompt 2) | 2026-11-24 | Same | None |
| `assets/concept/mr-kiri-v1-model-sheet.png` | Frames from the video above | 2026-11-24 | Same | Montage of 5 frames |
| `assets/concept/mr-kiri-v1-profile.png`, `mr-kiri-v1-three-quarter.png` | Kling AI (profile prompt) | 2026-11-24 | Same | None |
| `assets/faces/*.png` | Kling AI (Prompt 3, expression sheet 1) | 2026-11-24 | Same | Isolated; glitch, scanlines and bezel removed; transparent background; upscaled 4× |
| `assets/sprites/idle.png` | Leonardo AI, Hailuo 03 (image-to-video from `mr-kiri-v1-kling.png`) | 2026-11-24 | Free plan; public use allowed (confirmed by me) | Background removed; 16 frames 240×384 resampled; 2026-11-28: leftover background enclosed between the left arm and the body made transparent in all frames (edge pixels blended); the same for the small pockets around the left hand from frames 1–144 |

## Historical art in `kiri-v1`

The MIT code licence does not grant rights to the generated images or model weights.
The table above records early versions. My animation set changed on 29 November 2026.
The final files in `assets/sprites/` are inventoried below against the tag and its `clips.json`.

| Files | Evidence and limits |
|---|---|
| `idle.png`, `wave.png`, `talk_gesture.png`, `think_start.png`, `think.png`, `walk.png` | Replacement animation clips supplied to the project and cut into strips. The original idle terms above cannot establish the terms of this set. |
| `grab_start.png`, `grab.png`, `grab_end.png`, `sit_down.png`, `sit.png` | Same replacement batch. Source videos and generation receipts are absent. |
| `head.png`, `idle_preview.gif` | Historical head artwork and preview. Exact inputs and redistribution terms unverified. |
| `clips.json` | Project metadata describing frames and playback. |

Treat the art as unavailable for reuse until the corresponding generation records and redistribution terms can be established. Public display permission alone does not establish a right to relicense.

## Voice models (not in this repository)

Downloaded to `~/.local/share/abel/voice/` on the machine that runs the voice; nothing of them is committed here.

| Model | From | Licence | Use |
|---|---|---|---|
| Piper voice `en_GB-alan-medium` | `rhasspy/piper-voices` on Hugging Face; its model card names the dataset `mimic3-voices` `en_UK/apope_low` (a volunteer's recordings made for open-source speech synthesis) | "see dataset URL" in the model card: to be checked before any recording of the voice is published | a speaking voice, when `sound = "voice"` is chosen (other Piper voices can be installed and set in `voice.toml`) |
| whisper.cpp `ggml-base.en` | downloaded by `pywhispercpp` from the whisper.cpp model repository | MIT (OpenAI Whisper weights) | speech recognition |
| Keyword model `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01` | the `kws-models` release of `k2-fsa/sherpa-onnx` on GitHub (fixed address, pinned SHA-256) | as stated on that release: to be checked before the model is redistributed | the three spoken commands |
| Live-words model `sherpa-onnx-streaming-zipformer-en-20M-2023-02-17` (int8 files) | the `asr-models` release of `k2-fsa/sherpa-onnx` on GitHub (fixed address, pinned SHA-256); installed by the user with `abel-voice install live`, not shipped in this repository | Apache-2.0 (as stated on its model page on Hugging Face) | the user's words in the listening pill while they speak |
