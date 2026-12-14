# Model hub: design

Status: approved by the owner (2026-12-14) and built: part 1 (search, browsing, files, the fit estimate,
download) and part 2 (adding a pack to the server's config, restarting the server, removing a pack).

## What it is

A page in the Models section, "Hub", where the owner searches Hugging Face for model packs their model server
can load (Basalt's `.basalt` files), sees whether one fits the machine, downloads it with a progress bar, and
has it added to the server. Today that takes a browser, a terminal download, a file move, a hand edit of the
server's config file and a service restart.

## Why it needs a design first

It gives ABEL two things she does not have today:

1. **A download from the internet**, tens of gigabytes at a time. Section 5 of the principles forbids arbitrary
   network access and allows the network "only as a specific typed action".
2. **A change to the model server**: an entry in its config file and a restart of its service.

Both are built here as fixed, typed actions of the owner. Neither becomes a capability of a model.

## Rules

1. **The owner's commands only.** Search, download, cancel and remove are commands and page buttons. None is a
   tool: no brain, local or cloud, can search, download or install a model, and nothing a model reads can start
   one (principle 6).
2. **One site.** Requests go to `huggingface.co` over HTTPS, and a download may be redirected only to
   Hugging Face's own file hosts (a short fixed list of host endings, checked on every redirect). Anything else
   ends the request. No token, no cookie, no login: public repositories only.
3. **What leaves the machine:** the search text, the names of the repositories looked at, and the request
   itself (so the site sees the machine's address). The search text is checked like any outgoing text and
   refused if it looks like a secret. The page says this in one line.
4. **Every download asks**, with a card: repository and its author, file, size, the SHA-256 the site publishes
   for it, the free disk space before and after, and that the file comes from a third party. It can never be
   set to "don't ask".
5. **Only model packs.** A file must end in `.basalt` and its name is reduced to a plain file name (no folders,
   no leading dot). It is written into the one models folder named in the settings, nowhere else.
6. **Limits.** One download at a time. Refused when the file is larger than 80 GB or when less than 20 GB of
   disk would be left. A download can be cancelled; its partial file is kept for resuming and can be discarded.
7. **Checked before use.** The file is hashed while it arrives and compared with the SHA-256 from the site's
   file listing. Only a matching file is moved into the models folder. A mismatch keeps nothing.
8. **Logged.** Audit events `hub_search` (length of the text and number of results, not the text),
   `hub_download` (repository, file, size, hash, outcome), `hub_install`, `hub_remove`.

What the hash does and does not prove: it shows the file arrived whole and is the one the site lists. It does
not show the uploader is trustworthy. A pack holds weights, a tokenizer and a chat template (text the server
puts around each conversation), so a bad pack can make a model behave badly, and ABEL's own rules still apply to
whatever that model then asks for. Whether a pack can make the server itself run code is not known to this
design; the page therefore marks the engine author's own repositories, and shows downloads and likes for the
others.

## The page

Top to bottom, in the look of the other pages:

- **A search line** ("Search model packs"), sent on Enter, never while typing.
- **Browse** (the owner's wish after the first try): with no search text, every repository with packs, most
  downloaded first, eight to a page, with Next and Previous. The site's mark for the next page is taken from
  its `Link` header and checked; the address is built by us. Fetched pages are kept, so going back asks nothing.
  The page still asks the site nothing by being drawn: Browse is a button.
- **Results**, one row per repository: name, downloads and likes, a "Web page" button that opens the
  repository's page on the site in the owner's browser (`/hub web REPO`: the address is built from the checked
  name, never taken from the site's answers), a quiet "server's author" note where it applies, a
  note when its name or tags say uncensored or abliterated, and (the owner's wish at approval) **which of its
  packs run on this machine**, per precision: "NVFP4 34 GB: tight, MXFP8 62 GB: too large", with a light that is
  green when one fits, amber when the best is tight. For that, a search also asks for each result's file list
  (at most eight, four at a time).
- **A repository opened**: its `.basalt` files with size, precision (from the file name: NVFP4, MXFP8…) and a
  fit line worked out from this machine: "fits", "tight" (it runs, with little memory left for anything else) or
  "too large", with how much goes on the card and how much into memory. It is an estimate from sizes only, and
  says so: about 85% of a pack's size is held once loaded (measured on one 34 GB pack); what the card cannot
  take beside 3 GB for the desktop is held in memory; up to 40% of the machine's memory is "fits", up to 60%
  "tight". The pack this machine runs daily comes out as "tight", which is what was measured.
- **Download** on a file → the card → a progress row at the top of the page: bar, GB of GB, speed, time left,
  Cancel. The row is also there when the page is opened later, since the download runs in the core.
- **Installed**: the models the server lists, each with Remove.

## Download

Runs in a thread of the core with the standard library (no new dependency).

- Written to `MODELS/.partial/NAME.part` and resumed with a `Range` request. The hash is over the whole file,
  what was already here included, so a file that changed on the site between two parts fails the check and
  nothing of it is kept. A site that answers a `Range` request with the whole file starts over.
- While it runs, the core sends the avatar the `hub` page about once a second (the ordinary `page` message);
  the avatar changes only the progress in place.
- It survives the chat window closing. It does not survive a core restart, but the partial file does, and
  Download resumes it.
- Rest mode and a loaded model are not affected: the download uses disk and network, not the card.

## Adding it to the server

A downloaded pack is not usable until the server's config file names it and the server has been restarted.
After a download the page offers **Install**, with its own card:

- **The config entry**: file, a name (alias) proposed from the file name and editable, and the limits copied
  from the first model already in the config (KV precision, context size, memory kept free).
- **How it is written**: the new entry is inserted into the `models` list as text, so the owner's comments stay;
  a dated backup is kept beside the file; the result is checked to still parse before it replaces the original.
- **The restart**: `systemctl --user restart UNIT`, a fixed argument list on the one unit named in the
  settings. The card says that a loaded model is unloaded by it. If the owner declines the restart, the entry
  stays and the page says "after the next restart of the model server".

Two new settings with her other places on the Privacy page (`assistant.model_config`, `assistant.model_unit`),
both empty by default, both asking when set: the server's config file and its service unit. As built, the
code is `core/src/abel_core/hub_config.py`; Install and the restart are two cards, one after the other. Without them the hub still searches and downloads, and Install shows the entry to paste.

**Remove** takes the entry out of the config the same way, moves the file to the trash (never deletes it), and
asks for the restart.

Not built: offering "Add a brain" for the new model after an install (the owner adds a brain as before).

## Commands

`/hub` and `/hub search [TEXT]`, `/hub next`, `/hub previous`, `/hub files REPO`, `/hub web REPO`, `/hub back`, `/hub get REPO FILE`, `/hub cancel`,
`/hub discard FILE` (throw away an unfinished download), `/hub install FILE [ALIAS]`, `/hub remove ALIAS`,
`/hub restart`. A page button is its command typed, as everywhere.

## Protocol

No new message and no new version (14): a page named `hub` (the Models section's fifth page), and the core
may send that page unasked while a download runs. One new setting, `assistant.models_folder`: the one folder
a download may be put into. Setting it asks, like her other places.

## Pieces

- `core/src/abel_core/hub.py`: the site's two calls (search by the `basalt` tag, a repository's file list with
  sizes and hashes: both checked against the real site on 2026-12-14), the allowed hosts, the fit estimate,
  `Download` (resume, hash, limits), the config insert and removal. Pure parts separate from the network parts.
- `commands.py`, `pages.py`, `ipc.py`, `settings.py`, `audit` events, guide topic `hub`.
- Avatar: `Tab::Hub`, the progress row updated in place.

## Tests

A stand-in site on the loopback address. Cases that must fail safely: a redirect to another host; a redirect
to plain HTTP; a file name with folders, a leading dot or another ending; a listing without a hash; a wrong
hash; a file larger than listed; a file that changed between two parts; a full disk; a cancel mid-way; a second
download while one runs; a config file that does not parse; a config whose `models` list cannot be found; an
alias that already exists; a search text shaped like a key. And: no hub command appears among any brain's tools.

## Not in this design

Private or gated repositories (they need a token), other formats (GGUF), converting models, checking for newer
versions of an installed pack, downloading the voice models through the hub, and servers other than Basalt
(the page says so when the local server is another one).

## Decisions (the owner, 2026-12-14)

1. ABEL may restart the model server herself, after a card each time.
2. She may edit the server's config file: a text insert that keeps the comments, with a dated backup.
3. Third-party repositories are listed, with a note.
4. Search and download first (part 1), then install and remove (part 2).
5. Added at approval: say whether a model runs on this machine already in the search results, per precision.
