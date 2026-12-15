# The Points Avatar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** ABEL's mist becomes a loose cloud of wandering points that gathers into a sphere with turning layers while she thinks, in the overlay and in today's chat window.

**Architecture:** A new file, `points.rs`, holds all of her motion as plain numbers and turns them into a list of dots; it knows no GTK and is tested without a screen. `orb.rs` keeps only the widget: the clock, whose pace now follows what she does, and the drawing with cairo. The movement is shared by every orb that is her; each orb draws its own number of dots, because that number depends on its size.

**Tech Stack:** Rust 2024, GTK 4 (`gtk4` 0.11) and its cairo. No new dependency.

**Spec:** `docs/app-mode-design.md`, part 3 ("the avatar") and decision 1.

**Not in this plan:** the app window, `Super+A`, terminals; the sizes 72 and 150 have their dot counts but no widget yet. The IPC protocol does not change.

## Global Constraints

- cairo on the CPU only: no GL, no video, no new library.
- 30 pictures a second while she moves, 10 while calm, 0 when nothing changes, none while hidden.
- "Less motion" and GTK's own "animations off" give one still picture per state, with no clock running.
- Colour is the brain's (`overlay::Colour`); a change fades over 400 ms.
- The overlay takes no keyboard and no clicks. A surface's monitor is never changed while it is shown.
- Never hold a `RefCell` borrow in a `match`/`if let` scrutinee, or across a call that may borrow again.
- Work on a branch `points`. `master` keeps the mist until the owner has approved the points on the screen at both sizes.
- Private instances with a window run only through `dev-scratch/shots/shot.sh`. No `rm` in it, none may be added. The owner's services are never restarted by an agent.
- Commits: one short line, the owner as the only author, no trailers; stage by name, read `git diff --cached`; never bypass the hooks. English; public files say "the owner".
- Run from `avatar/`: `cargo test`, `cargo clippy --release`, `cargo build --release`. Read the result before a commit.

## Review Focus

1. **The key pressed again while she is leaving** (350 ms): she must come back, in the right corner and on the monitor in use. Task 3.
2. **A long pause between two pictures** (suspend, hidden for hours, days of running): she goes on from where she was, with no jump and no burst of turns. Task 1.
3. **A thought shorter than the gathering** (under 500 ms): she gathers part of the way and loosens, without a turn or a jump. Task 1.
4. **A microphone level that is not a number, or far over 1:** no dot leaves her square and nothing disappears. Task 1.
5. **Two of her on the screen at once** (overlay and chat window): both move at normal speed, not twice as fast. Task 2.

## Two choices the spec leaves open

- **While she waits for a yes or no she is calm, not thinking.** Today `Asking` shows the thinking mood. With the sphere that would say "at work" while it is the owner's turn, and would draw 30 pictures a second for as long as the card waits.
- **Appear and leave belong to the overlay only.** In the chat window she is simply there: the window maps her again on every change of page, and 900 ms of arriving each time would be in the way.

## Files

| File | Change |
|---|---|
| `avatar/src/points.rs` | new: the motion and the dots, pure |
| `avatar/src/orb.rs` | the mist goes; the widget, the clock and the drawing stay |
| `avatar/src/main.rs` | one orb is told instead of two lists; the level reaches her; leaving takes 350 ms |
| `avatar/src/state.rs`, `protocol.rs`, `pages.rs` | the words "slow mist" |
| `README.md`, `core/src/abel_core/guide.md`, `docs/DECISIONS.md`, `docs/screenshots/` | what she looks like, measured cost |
| `dev-scratch/shots/` (local only) | two switches for the measuring |

---

### Task 1: Her motion, as numbers (`points.rs`)

**Files:**
- Create: `avatar/src/points.rs` (tests in the same file, as elsewhere in `avatar/`)
- Modify: `avatar/src/main.rs` (`mod points;`)

**Interfaces:**
- Consumes: `overlay::Colour` (`rgb() -> (f32, f32, f32)`), `overlay::mixed(from, to, share)`.
- Produces:

```rust
#[derive(Clone, Copy, PartialEq, Debug, Default)]
pub enum Mood { #[default] Calm, Listening, Thinking, Speaking, Trouble }   // moves here from orb.rs

/// Where one orb is in coming and going; seconds since it began.
#[derive(Clone, Copy, PartialEq, Debug)]
pub enum Presence { Here, Arriving(f64), Leaving(f64) }
pub const ARRIVE: f64 = 0.9;
pub const LEAVE: f64 = 0.35;

/// One dot, in pixels of a square of the asked size. `light`: drawn in the lighter tint.
pub struct Dot { pub x: f64, pub y: f64, pub radius: f64, pub alpha: f64, pub light: bool }

pub struct Figure { /* private */ }
impl Figure {
    pub fn new() -> Figure;
    pub fn advance(&mut self, seconds: f64);
    pub fn set_mood(&mut self, mood: Mood);
    pub fn set_colour(&mut self, colour: Colour);
    pub fn set_still(&mut self, still: bool);
    pub fn set_level(&mut self, level: f32);
    pub fn word(&mut self);                         // a spoken word: a full pulse
    pub fn typed(&mut self);                        // a key was typed: a small one, never less than there is
    pub fn colour(&self) -> (f32, f32, f32);
    pub fn pace(&self) -> Option<Duration>;         // until the next picture; None: nothing will change
    pub fn dots(&self, size: i32, presence: Presence) -> Vec<Dot>;  // far ones first
}
pub fn count(size: i32) -> usize;
```

**The numbers** (seconds; `f64` everywhere, because `f32` time gets coarse after days):

- `count`: under 48 px 60, under 100 px 130, under 175 px 280, else 420. `Figure` keeps the four point sets from the start (about 900 points), so that one finished turn is applied to all of them.
- Home of point `i` of `n`: `y = 1 - 2(i + 0.5)/n`, angle `i * 2.39996`, on the unit sphere.
- `form` 0 (cloud) to 1 (sphere): up over 0.5 while `Thinking`, down over 0.9 otherwise, but not while a layer is turning. Eased in and out (cubic) where it is used.
- Turns start only at `form == 1`: 2 to 4 in a row, 0.35 each (eased in and out, cubic), 0.09 between, 0.8 of rest after the last. Layers along an axis: below -1/3, to 1/3, above. Never the same axis twice in a row. When the mood is no longer `Thinking`, the turn under way ends and the rest of the row is dropped.
- A layer at eased share `e` is turned by `e * 90°`; `lift = sin(πe)` makes its dots up to 4% farther out, 20% larger and 0.25 more opaque; the other dots move away from it along the axis by `0.13 * lift`.
- `sink` 0 to 1 over 0.5 towards `Trouble`, back over 0.5 otherwise; eased out (quartic). It sets `y = y(1 - 0.62s) + 0.62s`, `x = x(1 + 0.12s)`, opacity `1 - 0.4s`.
- `pulse` falls from 1 to 0 in 0.28, used squared (`w`): 7% larger, dots 25% larger and 30% more opaque. `typed` sets at least 0.55.
- Slow turning of the sphere's share: once in 60 s calm, 30 s listening and speaking, 14 s thinking, none in trouble; then a fixed tilt of 0.42 rad.
- `advance` takes at most 0.2 s at a time, whatever it is given; a negative or non-finite value is 0.
- `set_level`: not finite is 0, else clamped to 0..1. It counts only while `Listening`.

The bounds in the tests were checked against these formulas in a throwaway script (400 moments: 200 to 235 of 420 points on one side, 10 to 32 beyond the sphere, 20 to 51 light, nothing past 0.49 of the square).

**The cloud** is the one algorithm the tests do not determine. For point `i`, with `h(k) = hash(i, k, 0)` (today's `hash` of `orb.rs`, moved here), `t` her time and `p` the sphere's point after turning and tilt:

```rust
let wave = |k| (t * (0.28 + 0.22 * h(k)) + h(k + 20) * TAU).sin(); // every phase of its own, or the cloud clumps
let (far, angle) = (h(7).sqrt(), h(8) * TAU);
let flat = [far * angle.cos() + 0.2 * wave(10) + 0.1 * wave(11), far * angle.sin() + 0.2 * wave(12) + 0.1 * wave(13)];
let deep = 0.55 * wave(14) + 0.4 * wave(15);
let loose = 1.0 - form; // form already eased
x = p.x * (form + 0.35 * loose) + flat[0] * 0.75 * loose; // y the same with flat[1]
z = p.z * form + deep * loose;
```

**From there to a dot:** `d = (z + 1)/2`. Listening multiplies the distance from the middle by `1 + level * 0.16 * max(0, sin(5x + 7.7t)) * (0.4 + 0.3(z + 1))`. Arriving: `u` is the eased (quartic out) share of `(seconds - 0.35 h(6)) / 0.55`; distance times `1 + 0.45(1 - u)`, opacity times `u`. Leaving: share `v = seconds / 0.35`; distance times `1 + 0.3v²`, opacity times `1 - v`. Scale to the square: `0.37 * (1 + 0.1z)`. So that nothing is cut at her edge, a distance `r` from the middle over 0.40 of the square becomes `0.40 + 0.05 * tanh((r - 0.40)/0.05)`. Opacity `0.14 + 0.86d²`, under 48 px times 0.35 for `z < -0.1`. Radius in pixels `(0.52 + 0.45 * size/200) * (0.6 + 1.35d)`. `light` is `d > 0.86`, or `lift > 0.35 && d > 0.72`; never while sinking.

**Still:** `dots` uses fixed values and ignores the running ones: thinking is the sphere with the lower layer along y stopped at `e = 0.27`; listening a level of 0.5; speaking `w = 0.35`; trouble `sink = 1`; every presence counts as `Here`. `word` and `typed` do nothing. A colour arrives at once.

**`pace`:** `None` when still, or when fully sunk in trouble with `form` at 0, no turn, no pulse and the colour arrived. Otherwise 33 ms while anything but the wandering moves (mood thinking or speaking, listening with a level over 0, `form` over 0, a turn, a pulse, `sink` on its way, a colour on its way), else 100 ms.

- [ ] **Step 1: Write the failing tests**

Helpers: `run(figure, seconds)` calls `advance(0.033)` until the time is reached; `reach(dots, size)` is the largest distance of a dot from the middle, as a share of the size, its radius included; `same(a, b)` compares two lists of dots field by field.

```rust
#[test]
fn calm_is_a_cloud_and_thinking_a_sphere() {
    // A sphere has an empty-handed rim: no dot lies beyond its radius. The cloud has dots beyond it.
    let beyond = |f: &Figure| f.dots(190, Presence::Here).iter().filter(|d| ((d.x - 95.0).powi(2) + (d.y - 95.0).powi(2)).sqrt() > 190.0 * 0.375).count();
    let mut figure = Figure::new();
    assert!(beyond(&figure) > 5);
    figure.set_mood(Mood::Thinking);
    run(&mut figure, 0.53); // gathered, the first turn has hardly begun
    assert!(beyond(&figure) <= 2);
    figure.set_mood(Mood::Calm);
    run(&mut figure, 1.4); // a turn to end, then 0.9
    assert!(beyond(&figure) > 5);
    assert_eq!(figure.pace(), Some(Duration::from_millis(100)));
}

#[test]
fn the_cloud_is_even_and_every_point_goes_its_own_way() {
    let mut figure = Figure::new();
    for _ in 0..12 {
        run(&mut figure, 5.0);
        let dots = figure.dots(190, Presence::Here);
        let left = dots.iter().filter(|d| d.x < 95.0).count();
        let top = dots.iter().filter(|d| d.y < 95.0).count();
        assert!((170..=250).contains(&left) && (170..=250).contains(&top), "{left} {top}"); // of 420: no clump on one side
        let light = dots.iter().filter(|d| d.light).count();
        assert!((4..=105).contains(&light), "{light}"); // some stand out, not most
    }
}

#[test]
fn nothing_is_ever_cut_at_her_edge() {
    for size in [36, 72, 150, 190] {
        for mood in [Mood::Calm, Mood::Listening, Mood::Thinking, Mood::Speaking, Mood::Trouble] {
            let mut figure = Figure::new();
            figure.set_mood(mood);
            for level in [f32::NAN, f32::INFINITY, -3.0, 1.0, 900.0] {
                figure.set_level(level);
                figure.word();
                run(&mut figure, 0.4);
                for presence in [Presence::Here, Presence::Arriving(0.1), Presence::Leaving(0.3)] {
                    let dots = figure.dots(size, presence);
                    assert_eq!(dots.len(), count(size));
                    assert!(dots.iter().all(|d| d.x.is_finite() && d.y.is_finite() && (0.0..=1.0).contains(&d.alpha)));
                    assert!(reach(&dots, size) <= 0.5, "{mood:?} {size}");
                }
            }
        }
    }
}

#[test]
fn a_row_of_turns_is_two_to_four_never_twice_about_one_axis_and_leaves_the_sphere_whole() {
    for nth in 0..200 {
        let row = thought(nth); // private: Vec<Turn { axis: usize, layer: usize, back: bool }>
        assert!((2..=4).contains(&row.len()));
        assert!(row.windows(2).all(|two| two[0].axis != two[1].axis));
    }
    let mut figure = Figure::new();
    figure.set_mood(Mood::Thinking);
    run(&mut figure, 60.0);
    for set in &figure.sets { // private: [Vec<[f64; 3]>; 4]
        assert!(set.iter().all(|p| (p.iter().map(|v| v * v).sum::<f64>() - 1.0).abs() < 1e-6));
    }
}

#[test]
fn a_thought_shorter_than_the_gathering_makes_no_turn_and_no_jump() {
    let mut figure = Figure::new();
    figure.set_mood(Mood::Thinking);
    run(&mut figure, 0.3);
    figure.set_mood(Mood::Calm);
    let mut before = figure.form; // private, 0 to 1
    assert!(before > 0.5 && before < 0.75);
    while figure.form > 0.0 {
        figure.advance(0.033);
        assert!(figure.turning.is_none() && before - figure.form < 0.05); // private: Option<Turning>
        before = figure.form;
    }
}

#[test]
fn a_long_pause_is_one_short_step() {
    let (mut paused, mut not) = (Figure::new(), Figure::new());
    paused.advance(60.0 * 60.0 * 24.0);
    not.advance(0.2);
    assert!(same(&paused.dots(190, Presence::Here), &not.dots(190, Presence::Here)));
    for odd in [-5.0, f64::NAN, f64::INFINITY] {
        not.advance(odd);
    }
    assert!(not.dots(190, Presence::Here).iter().all(|d| d.x.is_finite()));
}

#[test]
fn trouble_sinks_dims_and_then_nothing_is_drawn_until_it_is_over() {
    let mut figure = Figure::new();
    let light = |f: &Figure| f.dots(190, Presence::Here).iter().map(|d| d.alpha).sum::<f64>();
    let calm = light(&figure);
    figure.set_mood(Mood::Trouble);
    run(&mut figure, 0.6);
    assert!(light(&figure) < calm * 0.8);
    assert!(figure.dots(190, Presence::Here).iter().all(|d| d.y > 190.0 * 0.45 && !d.light));
    assert_eq!(figure.pace(), None);
    figure.set_mood(Mood::Calm);
    assert_eq!(figure.pace(), Some(Duration::from_millis(33)));
    run(&mut figure, 0.6);
    assert_eq!(figure.pace(), Some(Duration::from_millis(100)));
}

#[test]
fn still_is_one_picture_for_each_state() {
    let mut figure = Figure::new();
    figure.set_still(true);
    let mut seen: Vec<Vec<Dot>> = Vec::new();
    for mood in [Mood::Calm, Mood::Listening, Mood::Thinking, Mood::Speaking, Mood::Trouble] {
        figure.set_mood(mood);
        assert_eq!(figure.pace(), None);
        let picture = figure.dots(190, Presence::Here);
        figure.word();
        figure.typed();
        assert!(same(&picture, &figure.dots(190, Presence::Arriving(0.0)))); // there at once, no pulse
        assert!(seen.iter().all(|other| !same(other, &picture)), "{mood:?} looks like another state");
        seen.push(picture);
    }
    figure.set_colour(Colour::Red);
    assert_eq!(figure.colour(), Colour::Red.rgb());
}

#[test]
fn a_word_a_key_and_a_colour_each_take_their_time() {
    let mut figure = Figure::new();
    figure.typed();
    let small = figure.pulse; // private
    figure.word();
    assert!(figure.pulse > small);
    figure.typed();
    assert_eq!(figure.pulse, 1.0); // never less than there is
    run(&mut figure, 0.3);
    assert_eq!(figure.pulse, 0.0);
    figure.set_colour(Colour::Blue);
    run(&mut figure, 0.2);
    assert!(figure.colour() != Colour::Green.rgb() && figure.colour() != Colour::Blue.rgb());
    run(&mut figure, 0.25);
    assert_eq!(figure.colour(), Colour::Blue.rgb());
}

#[test]
fn she_arrives_from_nothing_and_leaves_to_nothing() {
    let figure = Figure::new();
    let light = |presence| figure.dots(190, presence).iter().map(|d| d.alpha).sum::<f64>();
    assert_eq!(light(Presence::Arriving(0.0)), 0.0);
    assert!(same(&figure.dots(190, Presence::Arriving(ARRIVE)), &figure.dots(190, Presence::Here)));
    assert!(light(Presence::Leaving(LEAVE)) < 1e-9);
}
```

- [ ] **Step 2: Run them and see them fail**

Run: `git switch -c points && cd avatar && cargo test points`
Expected: it does not compile ("cannot find type `Figure`").

- [ ] **Step 3: Implement `points.rs`** with the interface and the numbers above. `orb.rs` is untouched and still has its own `Mood`; allow `dead_code` on the module until Task 2, no longer.

- [ ] **Step 4: Run the tests**

Run: `cargo test points`
Expected: 10 passed. If a bound in a test is missed narrowly, look at the picture (Step 5) before touching the bound.

- [ ] **Step 5: Look at it, and time it**

Add one `#[ignore]` test, `a_sheet_for_the_eye`: for each mood a row of seven pictures of 190 px (thinking at 0, 0.2, 0.32, 0.5, 0.69, 0.86 s and still; the others over their own time), dots drawn with cairo as in Task 2, written as a binary PPM to the path in `ABEL_SHEET`; then 300 pictures of 190 px while thinking, printing milliseconds for each.

Run: `ABEL_SHEET=<scratchpad>/sheet.ppm cargo test --release a_sheet -- --ignored --nocapture`, turn it into PNG, and compare it by eye with the owner's storyboard (`.superpowers/brainstorm/mockups/abel-sphere.html`).
Expected: the same states; a time near 0.8 ms a picture.

- [ ] **Step 6: Break each guard once and see a test fail** (the 0.2 s limit, the edge, the finite check of the level, "no turn before the sphere is whole"), and put it back.

- [ ] **Step 7: Commit**

```bash
git add avatar/src/points.rs avatar/src/main.rs && git diff --cached --stat
git commit -m "Avatar: her motion as points, not drawn yet"
```

---

### Task 2: The orb draws the points

**Files:**
- Modify: `avatar/src/orb.rs` (the mist, `frame`, the noise, `Orbs` and their tests go)
- Modify: `avatar/src/main.rs` (lines 124-146, 293-345, 405-430 today)

**Interfaces:**
- Consumes: all of Task 1's.
- Produces:

```rust
pub use crate::points::Mood;
impl Orb {
    pub fn new(size: i32) -> Rc<Orb>;
    pub fn another(&self, size: i32) -> Rc<Orb>;   // the same figure, another size
    pub fn widget(&self) -> &gtk::DrawingArea;
    pub fn set_colour(&self, colour: Colour);      // these six act on the shared figure: told once, all show it
    pub fn set_mood(&self, mood: Mood);
    pub fn set_still(&self, still: bool);
    pub fn set_level(&self, level: f32);
    pub fn pulse(&self);
    pub fn nudge(&self);
}
/// How long since the last picture of any of her: the figure is moved by the time that really passed.
fn passed(last: &Cell<Option<Instant>>, now: Instant) -> f64;
```

- [ ] **Step 1: Write the failing test** (in `orb.rs`)

```rust
#[test]
fn two_of_her_on_the_screen_do_not_make_her_faster() {
    let (last, start) = (Cell::new(None), Instant::now());
    assert_eq!(passed(&last, start), 0.0);
    let mut sum = 0.0;
    for step in 1..=30 { // two orbs, the second 5 ms after the first
        sum += passed(&last, start + Duration::from_millis(step * 33));
        sum += passed(&last, start + Duration::from_millis(step * 33 + 5));
    }
    assert!((sum - 0.995).abs() < 1e-6, "{sum}");
}
```

Run: `cargo test two_of_her`. Expected: it does not compile.

- [ ] **Step 2: Implement the widget.** What is shared: `struct Her { figure: RefCell<Figure>, last: Cell<Option<Instant>>, orbs: RefCell<Vec<Weak<Orb>>> }`, one `Rc` for all orbs of hers.
  - **A tick of an orb:** take its clock out of its cell (a one-shot timer that has fired must never be removed: GLib panics), advance the figure by `passed`, `queue_draw`, then start a `glib::timeout_add_local_once` for `figure.pace()`, or none. Only while the area is mapped; `unmap` removes the clock.
  - **Waking:** every setter changes the figure, lets go of the borrow, then for each live, mapped orb removes a waiting clock and ticks at once. Without this she would stay in the trouble picture, where no clock runs.
  - **Drawing:** the draw function only reads. A dot is `cr.arc` and `fill` in the figure's colour, or for `light` in that colour mixed 0.8 towards white (`overlay::mixed`).

- [ ] **Step 3: Follow it through `main.rs`.** `Orbs` is gone, so `inside` leaves `on_body`, `told` and `apply_motion`, and each pair of calls becomes one on `self.orb`. Also:
  - `Body::Level(value, over)`: besides the pill, `self.orb.set_level(if over { 0.0 } else { value })`.
  - `chat::Mood::Asking` goes to `orb::Mood::Calm` (see "Two choices").
  - `apply_motion`: `self.orb.set_still(less || !self.system_moves)`, as the spec asks for GTK's own switch too.
  - The crown's and the corner's orb must be kept alive as `inside` did it: a field `_inside: [Rc<orb::Orb>; 2]` in `Abel`.

- [ ] **Step 4: Run everything**

Run: `cargo test && cargo clippy --release && cargo build --release`
Expected: all pass, no warning, the `dead_code` allowance of Task 1 gone.

- [ ] **Step 5: Look at it in the real window**

Run: `dev-scratch/shots/shot.sh <scratchpad>/chat.png 8 --chat --page chat`, and once more with `--page behaviour`, for the small one.
Expected: the cloud above the conversation (190 px) and beside her name (36 px), nothing cut off.

- [ ] **Step 6: Commit**

```bash
git add avatar/src/orb.rs avatar/src/points.rs avatar/src/main.rs && git diff --cached --stat
git commit -m "Avatar: a cloud of points that becomes a sphere to think"
```

---

### Task 3: She arrives and leaves

**Files:**
- Modify: `avatar/src/orb.rs`, `avatar/src/main.rs` (`happened`, `place`)
- Modify (local only): `dev-scratch/shots/inside.sh`

**Interfaces:**
- Consumes: `Presence`, `ARRIVE`, `LEAVE`.
- Produces: `Orb::arrive(&self)`; `Orb::leave(&self) -> Duration` (how long it will take; zero when still). Both concern this orb alone. An orb that arrives or leaves ticks every 33 ms, whatever the figure's pace is.

- [ ] **Step 1: Write the failing test** for the one rule that can be had without a screen, `fn presence(began: Option<(bool, Instant)>, now: Instant) -> Presence` in `orb.rs` (`true`: arriving):

```rust
#[test]
fn arriving_ends_by_itself_and_leaving_stays_gone() {
    let start = Instant::now();
    assert_eq!(presence(None, start), Presence::Here);
    assert_eq!(presence(Some((true, start)), start + Duration::from_millis(500)), Presence::Arriving(0.5));
    assert_eq!(presence(Some((true, start)), start + Duration::from_secs(1)), Presence::Here);
    assert_eq!(presence(Some((false, start)), start + Duration::from_secs(9)), Presence::Leaving(LEAVE));
}
```

Run: `cargo test arriving_ends`. Expected: it does not compile.

- [ ] **Step 2: Implement it, and the leaving in `main.rs`.**
  - `Abel` gets `leaving: RefCell<Option<glib::SourceId>>`.
  - In `happened`, on hiding: the card, the chat box and the readout go at once, as today. Only `window.set_visible(false)` waits for `orb.leave()`; with a zero duration it is done at once.
  - `fn gone_now(&self)`: if a leaving is under way, take and remove its timer and hide the window. **`place` calls it first**, because it changes the monitor only while the window is hidden, and every way back (the key, a notice, the corner, opening the chat) goes through `place`.
  - On showing: `orb.arrive()` just before `window.present()`.

- [ ] **Step 3: Run the tests, then try the way back on a private instance**

Add to `inside.sh`, before the avatar starts: `[ -n "$DO" ] && (sleep 4; eval "$DO") &` (and nothing that deletes). With `A=$REPO/core/.venv/bin/abel`:

Run: `DO='for n in 1 2 3 4 5; do $A hide; sleep 0.15; $A show; sleep 0.4; done' dev-scratch/shots/shot.sh <scratchpad>/x.png 12 --show`, and while it runs list the layers (`hyprctl layers -j`, namespace `abel-overlay`, the address that is not the owner's).
Expected: after the last `show` the surface is there, in its corner; no panic and no GLib or GTK warning in the log the script prints. The same with a last `hide`: the surface is gone half a second later.

- [ ] **Step 4: Commit**

```bash
git add avatar/src/orb.rs avatar/src/main.rs && git diff --cached --stat
git commit -m "Avatar: she gathers when she comes and drifts apart when she goes"
```

---

### Task 4: What it costs, the words, and the owner's look

**Files:**
- Modify: `avatar/src/state.rs:31`, `avatar/src/protocol.rs:587`, `avatar/src/pages.rs:212`, `README.md` ("The orb"), `core/src/abel_core/guide.md` ("Panel"), `docs/DECISIONS.md`
- Modify (local only): `dev-scratch/shots/fake.py`, `AGENTS.md`, `AGENTS-HISTORY.md`
- Replace after the owner's yes: `docs/screenshots/chat.png`, `docs/screenshots/orb.png`

- [ ] **Step 1: Measure the whole program**, mist and points alike, on private instances. `fake.py` gets a delay before its answer from the variable `SLOW` (seconds), so that she thinks for as long as the measuring takes. Processor time is the difference of `utime + stime` in `/proc/PID/stat` over 20 s; memory is `Private_Dirty`. The process is the newest `abel-avatar`, never the owner's. The mist is measured with a release build of `master` in a git worktree.

| Case | How |
|---|---|
| calm, overlay alone | `--show` |
| thinking, overlay and chat window | `SLOW=40`, `--show --say hello` |
| less motion, overlay alone | the same as the first, with `less_motion` set in the private state |
| hidden | no argument |

Expected: hidden and less motion about 0; calm no more than the mist; thinking under 6% of one core. **Over either limit: stop and show the owner the numbers** instead of lowering the frame rate on your own.

- [ ] **Step 2: Change the words.** `/motion` and the Motion row: "less: no fades, a still figure, no pulses". README and guide: points instead of mist; a loose cloud when calm, a sphere with turning layers while she thinks, a low dim layer when something is wrong; the cost as measured. `DECISIONS.md`: the table of Step 1, and the two choices at the top of this plan.

Run: `grep -rn -i '\bmist' avatar/src core/src README.md` (expected: nothing but history), then `cargo test` in `avatar/` and `uv run pytest -q` in `core/` (the guide is checked there).

- [ ] **Step 3: Commit**

```bash
git add avatar/src/state.rs avatar/src/protocol.rs avatar/src/pages.rs README.md core/src/abel_core/guide.md docs/DECISIONS.md && git diff --cached --stat
git commit -m "Avatar: points in the guide and the README, measured cost"
```

- [ ] **Step 4: The owner looks at it.** They build the branch and restart `abel-avatar` themselves, and judge: how fast the points wander when calm; how fast they gather; the turns; trouble (model server off); 36 px beside her name on a page; a spoken question from start to end; `Super+M` twice in quick succession; less motion. Say plainly what was never checked by hand: the key, the microphone, real speech. Changes of speed are constants in `points.rs`.

- [ ] **Step 5: After their yes:** new screenshots for the README through the private instance, commit, and ask before merging `points` into `master`. The push is the owner's.
