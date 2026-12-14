# The front-end redesign: direction A, "Crown"

Status: approved direction (the owner chose A of three mockups, 2026-12-13), built one area at a time.
After each step: a screenshot of the real app, a critique against the brief, fixes, and the owner's look
before the next step.

## What it is

ABEL is a soft mist orb whose colour follows the brain that answers. The window belongs to her: she sits
at the head of the conversation, the window's light falls from her, and everything else is quiet.

- **Her orb** is the one the app draws today (`avatar/src/orb.rs`), only larger and at the top.
- **Surfaces:** a near-black window (`#07090c`) with one radial tint in the accent colour from the top;
  darker and lighter layers instead of borders; glows are box-shadows or our own drawing. No blur.
- **Accent:** the brain's colour, named once (`@abel_accent`) and cross-faded over 400 ms when it changes.
- **Type:** Inter for everything; JetBrains Mono only for code, paths and figures. No capitals for labels.
- **Motion:** new messages fade and rise, hover eases, folds slide. All of it stops with GTK's
  "animations off" setting and with her own "less motion" switch.

The avatar stays presentation only. No rule, tool or protocol message of the core changes.

## Steps

1. **Chat.** The top bar (her name, five sections as words with a glowing underline), her orb and state
   in words above the conversation, a reading column, her answers as tinted cards, quieter fold and
   facts line, code with colours (a small tokenizer of our own: no new dependency), a floating input
   bar with attach, the "/" hint and a send button, quieter quick actions, the accent cross-fade, and
   a small reaction of the orb while the owner types.
2. **Machine and model.** The drawer on the right goes. Model, brain and context, CPU, RAM, GPU and
   VRAM become five small rings under her that fold to dots (remembered). The direct chat's sampling
   panel keeps sliding in from the right.
3. **Pages.** One short line per setting, the longer explanation behind "?"; fewer, grouped tiles with
   no card look; a small orb in the corner; the command palette (Ctrl+K) over pages and settings,
   built from what the core already describes; the "less motion" switch on the Behaviour page.
4. **Overlay.** The orb in its corner, ring dots under it, her card and the listening pill in the same
   surfaces and type. Its rules stay: no keyboard, no clicks except Yes and No.

## Left out on purpose

- **Answers written live in the main chat.** That needs a new message from the core; the finished
  answer keeps being typed out by the clock. To be proposed separately.
- **A Retry button.** It would be a new command.
- **Fading edges on the conversation.** GTK has no masks; a gradient strip over a tinted background
  shows as a band. Left out unless a screenshot shows the need.

## What must not break

The overlay's focus rules, confirmation cards, the listening pill, the pages protocol (14), zoom
(Ctrl +/-/0 and Ctrl+wheel), and every existing test.
