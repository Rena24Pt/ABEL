# The agents' workspace

I chose a live view of one headless sway desktop. I can see real windows tile, float and open dialogs together. My desktop stays separate. This supersedes the December 17 snapshot design.

## Using it

Install sway, bubblewrap, slirp4netns and wayvnc. Install grim for optional previews. Use Arch Linux with unprivileged user namespaces and a working network namespace helper. I tested wayvnc 0.10.2. The core first looks for system binaries, then the private installation under `~/.local/opt/abel-workspace-0.10.2/usr`. No viewer library is required.

1. Choose a trusted project in the app. Start an agent, or source the matching file in `contrib/shell` and use its function from a project. `abel agent codex` is an example of the same protected route.
2. Sign in separately using a flow supported by the CLI inside the guest, such as a device code. Host logins and browser callbacks to host loopback are unavailable: a browser sign-in opens in the guest's own Chromium, with no accounts, so finish a code sign-in in your own browser or on another device. The supervisor gives Claude Code and Codex the hooks that report their state; trust Codex's once in its `/hooks`. A CLI that needs host keyrings, GUI portals, X11 or an unavailable interpreter may fail.
3. When a guest window appears, open Workspace. Use the guest window menu to focus one or Window list to see snapshots, return to its terminal or request a close. Reduced motion starts in the list. Look again refreshes the pictures.
4. Choose **Take control** to forward focused keystrokes, clicks, motion and wheel events to the shared desktop. Alt+Space toggles floating, Alt+drag moves floating windows and Alt+F toggles fullscreen, where host shortcuts permit. **Hand back** and Ctrl+Esc release input. Focus loss, leaving the view, guest window changes, disconnection and a five-minute limit also release it. Reconnect starts in watch mode. No global input grab.

Treat all guest pixels as untrusted. A guest can imitate dialogs, redirect focus, capture the guest output and observe anything typed there. Never type a host password. All agents on this display belong to one trust group.

## Boundaries and lifetime

- The core starts sway with headless outputs only, software rendering and Xwayland disabled. Sway and wayvnc run in separate Bubblewrap environments with private networking and minimal filesystems. Sway keeps host PID numbering for window attribution. The compositor has its private runtime folder. The bridge gets the display socket and an empty directory for its own sockets. Neither needs the user's desktop.
- The host supervisor launches a guest only after Bubblewrap and slirp4netns have set up isolation. It exposes the selected project, [private Git metadata for linked worktrees](workflow/git-security.md), a persistent per-CLI home under `$XDG_STATE_HOME/abel/agent-homes` (default state root `~/.local/state`), a minimal system tree, the guest display and a session relay. It uses a fresh environment. The guest has its own process and network namespaces and no host runtime, compositor management socket, desktop bus, X11 or shared clipboard. A picture I paste into its terminal is saved in `pasted` in its CLI home, where every later agent of that kind can read it, and only its path is typed. The supervisor binds hook reports to the terminal and launch.
- Inside the guest the CLI home is mounted at `/var/lib/abel-agent`. The virtual network reserves `100.127.254.0/24` from shared address space. Host routes in this range may be shadowed inside the guest. The guest can reach the network including LAN services. Slirp disables host loopback. This is no domain allowlist. Project secrets remain available. In the main checkout the guest can read Git metadata. In a linked agent checkout it gets a private Git directory and read-only owner objects. Keep host service code and private material outside the shared tree. CLI homes are shared between launches of the same kind. Read [SECURITY.md](../SECURITY.md) before choosing a project.
- The desk checks the window tree about every two seconds while watched. The broker subscribes to window events during control and drops input on focus, new-window or close events. The window marker is a hint. Focus and close require the current capture identifier and container ID.
- The private wayvnc server exists only for a viewer. The core decodes raw RFB rectangles and checks dimensions before GTK receives pixels. Watch mode disables input at both ends. No clipboard, drag and drop, file, resize or URL protocol reaches GTK. Input and pixels are excluded from model context and the audit log.
- The viewer closes when hidden. The list stores up to 64 MiB of previews while visible. I use a dedicated worker to start Sway because Linux ties Bubblewrap's parent-death signal to the thread that started it. The worker survives short IPC requests and stays alive through recovery. Sway needs no wallpaper helper. The core stops Sway and releases the worker a minute after the last agent ends or during shutdown.
- After compositor loss the core allows an immediate recovery while agents remain, including registered outside processes. Failed starts and repeated crashes have a one-minute retry interval. Check the core log for startup errors, exit status or a readiness timeout. A running guest retains its original socket mount. Its terminal warns when that socket changes. Restart that job for new windows. Outside registrations are in memory and must be renewed after a core restart.

## Verification

A private shot.sh run used an updating GTK entry on sway and a Broadway viewer. A synthetic key reached the entry during control. A short run sampled process RSS and CPU ticks from procfs every 100 ms. Peak RSS was about 45 MiB for sway, 54 MiB for wayvnc and 64 MiB for the debug viewer process. Observed CPU was roughly 1%, 1–2% and 4% of one core respectively over about four seconds with a light workload. These are whole-process figures including shared pages. They exclude the guest app and Python core. This is not a sustained video benchmark. The raw canvas is 3.52 MiB at 1280 × 720, with a 20 fps server cap. No viewer server runs while hidden.

For wire details see [protocol 26](ipc-protocol.md). Test only on private displays using stand-ins. Never start a real coding agent as a probe.

## What was tried first, and why it changed (2026-12-17)

The first design kept the agents' windows in Hyprland, on a hidden special workspace, sorted out by a Lua hook that read
each new window's environment for the agent marker. Tried on my machine with test windows, the hook always found the
marker, but Hyprland 0.57 decides a new window's workspace and focus before a Lua hook can change them:

| Tried | Result |
|---|---|
| A tag set in `window.open_early`, and window rules on that tag | The window opened on my workspace, with the focus: the tag comes too late for the rules |
| The hook also moves the window to the special workspace | The special workspace opened over my second monitor, with the focus |
| The hook moves it to workspace 99, which no monitor shows | The monitor switched to workspace 99, with the focus |
| A one-time rule for that window, made in `window.open_early` | Not applied to that window |

Also learned: a window on a hidden workspace keeps drawing and `grim -T` can take its picture; Hyprland's Lua has `io` and
`os`. The hook was taken out of my config again. So the windows must never reach Hyprland.
