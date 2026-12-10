# Image and video brains: design

> **History.** Written when the project was still Mr. Kiri, a sprite character, and uses the names of that
> time (`kiri`, "he"). Nothing in it was built.

Status: **parked by the owner (2026-11-30)**: written and reviewed, not approved for building and not built.
It would be used too rarely to be worth it now. Kept so it can be picked up later; the service's API should be
read again first, since it will have changed.

## Intent

Now and then the owner wants a picture or a short video made from a description: inspiration for a design, a
quick idea made visible. They have a Venice AI subscription and want to reach it through Mr. Kiri, in the
panel's chat, where a result can be seen properly. It will be used rarely, so it has to be small, safe with
money, and need no upkeep. It must not cost anything (context, memory, attention) on the days it is not used.

## Goals

1. `/image DESCRIPTION` makes one to four images and shows them in the chat; `/video DESCRIPTION` makes a
   short video and shows a tile for it when it is ready.
2. Before anything is sent or spent, a card shows what goes out (the description, as typed), to which service
   and model, what it will cost in the owner's currency, and where the result is saved.
3. Results are files in the owner's own folders, with the description kept beside each, so they outlive the chat.
4. A video does not block the conversation: he can be talked to while it is made, and a restart of his core
   does not lose a video that was already paid for.
5. The models and their prices come from the service; nothing about them is written into the program.

## Non-goals

- The local model proposing or writing image requests (plain-words "make me a picture of..."). The commands are
  the owner's own.
- Editing or upscaling an image, style references, image-to-video, music, anything that sends one of the
  owner's files out. Text in, media out, only.
- A gallery or studio page in the panel. The files are in a folder; the file manager is the gallery.
- Other providers. The design leaves room for one (a backend behind a small interface), but only Venice is built.

## Anti-goals (it has failed if)

- money is spent, or a description leaves the machine, without the owner's yes on a card that showed the price;
- a model, a file he read, or a notice can start an image or a video (no tool exists for it; only the two
  commands on the avatar's own connection and the terminal);
- a description that contains something secret-shaped is sent (the outgoing check that guards cloud tasks
  applies);
- the avatar shows or the core opens a file that is not one this feature saved itself;
- what the service returns is trusted: a "picture" that is not a picture, a file of any size, a download
  address that points somewhere else;
- a video job blocks him, runs for ever, or is paid for twice because of a retry;
- the feature costs context on ordinary requests (it adds no tool and no line to the model's instructions).

## Constraints

- The security principles hold as they are. A media request is a `cloud`-level action: it is governed by
  principle 7 (shown, asked, budgeted, logged) and by the brain's own profile (principle 10).
- The avatar still decides nothing and never acts on the system. It may read an image file to show it, and
  only a file the core named inside the media folders.
- No new dependencies in the core (HTTP with the standard library) and none in the avatar (GTK's built-in
  image loading; PNG and JPEG only, because WebP needs a loader package that is not installed).
- Low resource use: a tile holds a scaled-down picture, never the full image; measured.
- The owner's API key is never seen, printed or typed by an agent working on this. Live checks use the key the
  owner stored, through Mr. Kiri himself, and each live check that costs money is asked first.
- English everywhere; public files say "the owner"; no home paths in committed files.

## Facts this rests on (Venice's documentation, read 2026-11-30)

- Base `https://api.venice.ai/api/v1`, `Authorization: Bearer KEY`.
- Images: `POST /image/generate` with `model`, `prompt`, optional `width`/`height` or `aspect_ratio`, `variants`
  (1 to 4), `format` (`png`, `jpeg`, `webp`), `safe_mode` (default true: adult content is blurred), `seed`,
  `negative_prompt`. Answer: JSON with `images` (base64). One request, seconds.
- Video: `POST /video/quote` (price in USD for a model, duration, resolution), `POST /video/queue` (answers a
  `queue_id`, for some models a `download_url` valid 24 hours), `POST /video/retrieve` (JSON `PROCESSING` with an
  average time, or the MP4 itself when done), `POST /video/complete` (clean up). Suggested polling: 5 seconds.
  No safe mode for video; what a model allows is the model's own rule.
- `GET /models?type=image|video` lists models with limits (`promptCharacterLimit`, sizes, durations,
  resolutions) and prices (USD per image, per second of video).
- Errors: 401 bad key, 402 no balance, 422 content refused (with a suggested prompt), 429 slow down, 503 busy.
- A subscription includes an API allowance; beyond it, use is billed. So the price is real money.
- Not verified, to be checked in the first build step with one cheap real request (asked first): the exact
  shape of the models list's price fields, and whether the owner's key is accepted for these endpoints.

## Approaches considered

- **A. Two commands, the owner's only (chosen).** `/image` and `/video`, a card with the price, a tile in the
  chat, a file on disk. No tool for the model. Smallest, and nothing a model reads can spend money.
- **B. A plus a tool the local model may propose.** More natural, especially by voice, but it adds a tool to
  every request and lets read content suggest spending. Not worth it for rare use. Rejected by the owner.
- **C. A studio page with a gallery, model picker and history.** A lot of interface for something used rarely.
  Rejected by the owner.

The owner chose A, with images and video both. Images are built first; video is a second step of the same design.

## The design

### A media brain

A fourth brain kind, `media`, in `brains.toml`:

```toml
[brains.venice-media]
kind = "media"
url = "https://api.venice.ai/api/v1"
key = "venice"              # the name of a sealed key (/brain key venice)
image_model = "..."         # the default for /image; not set: the first one the service lists
video_model = "..."         # the default for /video
safe_mode = true            # images: blur adult content (the service's own switch)
budget_per_request = 0.50   # in the owner's currency, the field every paid brain has; not set: the general one
```

- It is always off-machine and always asks: `ask` is refused for this kind (in the loader and in the settings),
  because every request has its own price. It is never a chat brain, never the default for chat or cloud
  tasks, never the rest stand-in: each of those lists leaves media brains out.
- `/brain add` gets it as a fourth kind; `/brain` lists it; the panel's brains page shows its fields through
  the existing settings machinery. Turning `safe_mode` off asks with a card (a new "turned off" rule in the
  widening table) and so does raising `budget_per_request` (the existing rule).
- `[defaults] media = "NAME"` names the brain the two commands use when there are several.

### The commands (the owner's own; terminal and chat box)

```
/image [--model M] [--ratio 1:1|16:9|9:16|4:3|3:4] [--n 1..4] DESCRIPTION
/video [--model M] [--seconds N] [--res 480p|720p|1080p] [--ratio ...] DESCRIPTION
/video                      what is being made, or the last result
/video forget               give up on a video that never arrives
/media                      the last ten results; /media open N opens one; /media folder opens the folder
```

- In the chat box, Enter on `/image` or `/video` with nothing after it opens the usual picker: model (name and
  price, from the service), then ratio, then for video seconds and resolution; the description is typed last.
- Options the chosen model does not support are refused before the card, with what it does support.
- These are not tools. The model is not told they exist.

### What happens on `/image`

1. **Checked before the owner is asked:** a media brain exists and has a key; the description is not empty,
   fits the smaller of the outgoing check's limit (4,000 characters) and the model's own, and passes the
   outgoing check (nothing secret-shaped); the model and options are among what the service lists; the price
   can be worked out and fits the request budget and today's budget. **A model whose price cannot be worked
   out from the service's list is refused** ("I cannot tell what that one costs"); the list price is always
   what is shown and counted, whatever allowance the owner's plan includes.
2. **The card** (`level` cloud, `action` image): service and model, the description exactly as it will be sent,
   size and count, safe mode on or off, the price ("about EUR 0.04 for 4 images, an estimate"), and the folder.
   Anything but yes: nothing is sent.
3. **The request**, with `format: "png"`, a 120 s timeout, no retry on a timeout (a retry could be paid twice):
   a failure is told plainly with the service's reason (a refused description shows the service's own
   suggested wording as text, never applied by itself).
4. **What comes back is checked:** each image must decode from base64, be at most 25 MB, start with the PNG
   signature, and say in its header a width and height of at most 8192. Anything else is dropped and said.
   (The core has no image decoder; the header check keeps an absurd picture away from the avatar's.)
   Like `/cloud`, `/image` holds the conversation until the answer is there (seconds; at most 120).
5. **Saved** as `~/Pictures/Kiri/2026-11-30-153012-poster-in-1930s-broadcast-style-1.png` (date, time, a slug of
   the first words, a number), created without overwriting, with a `.txt` beside it holding the description,
   model, seed, size and price. The folder is created on first use.
6. **Shown:** a `media` message to the avatar, and a line in the chat ("Made 4 images: ..."). This is shown
   only: it is not part of what the model is given, not kept in a saved chat, not in a conversation note. The
   audit log gets `media_run` (kind, brain, model, count, cost, asked, ok or the error code), never the
   description. `spent_today` counts `media_run`.

### What happens on `/video`

1. Checked as above; the price comes from `/video/quote` (one free request to the service, made before the
   card; it sends the model and the options, not the description).
2. The card shows the quoted price and says that it takes a few minutes.
3. On yes the job is first written to `<state>/kiri/media-jobs.json` as "being sent" (model, options, the file
   name it will get, the price, when; mode 600), then queued, then the record gets its queue id. The price
   is counted as spent when the service accepts the job (it refunds what it refuses).
   **If the queue request gets no answer** (a timeout, or the core dies in that moment) the job may or may
   not exist at the service, and there is no way to ask: it is never sent again by itself. He says so
   ("I do not know whether that video was started; your Venice account shows it"), counts the price as
   spent to be safe, and the record is closed as "unknown".
4. A background thread asks for it every 5 s. He says "Started. I will tell you when it is ready." and can be
   talked to meanwhile. The panel shows a progress line (elapsed against the service's own average).
5. When it is done the MP4 is taken from the answer itself, or from the `download_url` the service gave. That
   address is fetched only when it is HTTPS and resolves to a public address (never this machine or the
   local network), with no key or other header of the owner's sent, no redirects followed, and the size cap;
   checked (at most 300 MB, an MP4 signature), saved under `~/Videos/Kiri/` like an image, and the job is
   closed at the service (`/video/complete`). He says so with a notice, which reaches the owner wherever
   they are (the speech bubble when the chat is closed).
6. One video at a time. After 20 minutes without a result he stops asking and says so; the job stays in the
   file and `/video` tries once more. `/video forget` drops a job that will never finish (the owner's own
   command; it says that the money, if spent, is not coming back). When the core starts with a job that has
   a queue id, it goes on asking.

### In the chat

- Protocol 7: `{"type": "media", "kind": "image"|"video", "files": [{"path", "name"}], "caption", "cost"}` and
  `{"type": "media_progress", "text", "fraction"}` (fraction may be null).
- **Image tile:** the pictures side by side (up to four), each scaled to fit (at most 480 px on its long side,
  360 at the small size), with the caption under them. The avatar loads a file only when its real path is
  inside the pictures folder the core named in `hello`; otherwise it shows the name only. A click on a
  picture sends `/media open N`.
- **Video tile:** no moving picture in the chat (playing video would need new libraries): a tile with the
  name, length, size and two buttons, Open and Folder.
- `/media open N` and `/media folder` are the owner's own commands: the core checks that the real path is
  inside one of the two media folders, then opens it with the default program by calling the opening code
  directly (the `open_path` tool would ask; this is the owner's own click), and logs it.
- At the small size a tile is one of the newest entries like any other; the speech bubble never shows media,
  it says "Your image is ready" and the chat has it.

### Where it lives in the code

- Core: `media.py` (the `MediaBackend` interface, `VeniceMedia`, the request checks, saving, the job file and
  the job thread), `media_commands.py` (the three commands and their menus), small additions to `brains.py`
  (the kind and its fields, kept out of the chat, cloud and rest defaults), `settings.py` (its fields and what
  widens), the money (today's spend, the day budget and the currency live on `CloudService` today and exist
  only when a cloud agent is configured: they are moved to a small object of their own that media uses too),
  `ipc.py` (the two messages; the pictures folder in `hello`), `pages.py` (nothing new: the brains page
  already shows every brain).
- Avatar: `media.rs` (pure: which paths may be loaded, the tile's sizes) and the tile in `chat.rs`.
- The HTTP client is one small function over `urllib` with a timeout, a size cap on what is read, HTTPS only,
  and no automatic redirects.

## Testing

- A fake service (a local HTTP server in the tests) for every path: success, each error code, a slow answer, a
  body that is not JSON, an image that is not a PNG, one that is too big, a video that never finishes, a
  download address with another scheme, on this machine or on the local network, or one that redirects; a queue
  request that never answers.
- Each anti-goal has a test: no request leaves before a yes; a secret-shaped description is refused before the
  card; nothing reaches the commands from the notice socket or a tool; a path outside the media folders is not
  opened and not loaded; a timeout is not retried; a restart picks the job up and does not queue it again.
- Money: the card's price equals what is logged; `spent_today` includes it; a request over the budget is
  refused before the card.
- Avatar: the path rule and the sizes as pure functions; the tiles by screenshot; memory measured with four
  images shown (limit: 8 MB above the panel without them, given back when the entries leave the list).
- Live, each asked first because it costs money: one image on the cheapest model, one short video on the
  cheapest model, a deliberately refused description.

## Left to the builder

Exact field and message names (recorded in `docs/ipc-protocol.md`), the slug rule, how the picker orders
models (cheapest first is suggested), the wording of the cards, how many results `/media` remembers (ten is
suggested, kept in the state folder), and the tile's look within the panel's style.
