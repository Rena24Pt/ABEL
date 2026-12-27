//! Test only. The driver passes connected AF_UNIX endpoints. No listener,
//! authentication simulation or fallback from a failed avatar connection.
use super::*;
use crate::plan_view::by_hand::{button, save, texts, wait};
use std::fs::File;
use std::os::fd::FromRawFd;
use std::os::unix::fs::FileTypeExt;
use std::path::PathBuf;
use std::time::Instant;

impl Host {
    fn settle(&self) {
        let start = Instant::now();
        while self.session.borrow().pending {
            assert!(start.elapsed() < TIMEOUT);
            wait(10);
        }
        wait(150);
    }
}

fn capture(window: &gtk::Window, frame: &gtk::Box, state: &str) {
    let Some(folder) = std::env::var_os("MC_SHOTS") else { return };
    for (font, size) in [("Adwaita Sans 10", "normal"), ("Adwaita Sans 14", "large")] {
        gtk::Settings::default().unwrap().set_gtk_font_name(Some(font));
        for w in [1240, 600] {
            window.child().unwrap().set_size_request(w, 900);
            wait(200);
            assert_eq!(frame.width(), w);
            let path = PathBuf::from(&folder).join(format!("{state}-{w}-{size}.png"));
            assert!(!path.exists());
            save(frame, path.to_str().unwrap());
        }
    }
}

fn endpoints<const N: usize>(fds: [i32; N]) -> [File; N] {
    for (i, fd) in fds.iter().enumerate() {
        assert!(*fd > 2 && !fds[..i].contains(fd));
    }
    fds.map(|fd| {
        // SAFETY: parent passes distinct owned descriptors exclusively for
        // this ignored test. Each descriptor is transferred to File once.
        let socket = unsafe { File::from_raw_fd(fd) };
        assert!(socket.metadata().unwrap().file_type().is_socket());
        socket
    })
}

#[test]
#[ignore = "only via the private Python transport driver on an isolated display"]
fn recheck() {
    let env = |name| std::env::var(name).unwrap();
    let target = Target::new(1, env("MC_RUN")).unwrap();
    let expected = env("MC_EXPECT");
    let stale = env("MC_CASE") == "stale-reconnect";
    let fds = env("MC_FDS").split(',').map(|s| s.parse().unwrap()).collect::<Vec<_>>();
    let sockets = endpoints::<5>(fds.try_into().unwrap());
    let (window, frame, ui) = window(false);
    let h = Host::new(ui, target.clone());
    window.present();
    for (i, socket) in sockets.into_iter().enumerate() {
        h.pair.replace(Some(Wire::paired(socket)));
        if i == 0 || (!stale && i == 3) {
            h.open(target.clone());
        } else {
            h.refresh.emit_clicked();
        }
        assert!(!h.ui.record.borrow().accepted());
        h.settle();
        let record = h.ui.record.borrow().clone();
        let visible = texts(frame.upcast_ref()).join("\n");
        eprintln!("Read {i} · {} · cursor {}", record.status(), record.cursor());
        if stale {
            assert!(!record.accepted() && !visible.contains("Accepted by owner"));
            if i < 3 {
                assert!(record.disconnected && record.view.is_none() && record.events.is_empty());
                capture(&window, &frame, ["interrupted", "older", "older-again"][i]);
            } else {
                assert_eq!(record.status(), "Historical acceptance");
                assert_eq!(record.cursor(), 62);
                capture(&window, &frame, ["reconnected", "refreshed"][i - 3]);
            }
        } else {
            if i == 1 || i == 3 {
                assert!(record.complete() && !record.reviewed());
                assert_eq!(record.status(), "Verification paused");
                assert!(visible.contains("Checkout busy") && !visible.contains("Clean review"));
            } else {
                assert_eq!(record.status(), expected);
                assert_eq!(record.accepted(), expected == "Accepted by owner");
            }
            capture(&window, &frame, ["initial", "contention", "released", "cold", "reconnected"][i]);
            if i == 3 {
                h.refresh.emit_clicked();
                h.settle();
                assert!(h.ui.record.borrow().disconnected);
                capture(&window, &frame, "disconnected");
            }
        }
        h.pair.take();
    }
    h.stop();
    window.close();
}

#[test]
#[ignore = "only via the private Python transport driver on an isolated display"]
fn observe() {
    let env = |name| std::env::var(name).unwrap();
    let target = Target::new(1, env("MC_RUN")).unwrap();
    let expected = env("MC_EXPECT");
    let [first, second] = endpoints(["MC_FIRST", "MC_SECOND"].map(|name| env(name).parse::<i32>().unwrap()));
    let (window, frame, ui) = window(false);
    let h = Host::new(ui, target.clone());
    h.pair.replace(Some(Wire::paired(first)));
    h.open(target.clone());
    assert_eq!(h.ui.record.borrow().status(), "Loading Run");
    window.present();
    h.settle();
    let before = h.ui.record.borrow().clone();
    assert_eq!(before.status(), expected);
    let visible = texts(frame.upcast_ref()).join("\n");
    assert!(!visible.contains("replay") && !visible.contains("recording"));
    assert!(visible.contains(&expected));
    if expected == "Run unavailable" {
        assert!(before.view.is_none());
        capture(&window, &frame, "unavailable");
        window.close();
        return;
    }
    let v = before.view.as_ref().unwrap();
    assert!(before.complete() && v.run == target.run && v.policy == env("MC_POLICY"));
    assert!(visible.contains("Connected · offline pilot"));
    assert_eq!(before.accepted(), expected == "Accepted by owner");
    if before.accepted() {
        let retry = env("MC_RETRY").parse::<usize>().unwrap();
        assert_eq!(before.owner_count(), if v.policy == "step" { 7 } else { 3 } + usize::from(retry != 0));
        if retry != 0 {
            let attempts = before.step_jobs(2 * retry);
            assert_eq!(attempts.len(), 2);
            assert_ne!(attempts[0].job, attempts[1].job);
            assert_eq!(attempts[0].snapshot, attempts[1].snapshot);
            assert_eq!(attempts[0].outcome, "incomplete");
            assert_eq!(attempts[1].outcome, if retry == 1 { "changes" } else { "clean" });
        }
    }
    capture(&window, &frame, "connected");
    if before.accepted() {
        let step = if env("MC_RETRY") == "1" { 2 } else { 4 };
        button(frame.upcast_ref(), state::STEPS[step]).unwrap().emit_clicked();
        wait(150);
        let rows = texts(h.ui.list.upcast_ref()).join("\n");
        for attempt in before.step_jobs(step) {
            assert!(rows.contains(&attempt.id));
            assert!(rows.contains(&format!("Open snapshot  {}", &attempt.snapshot[..8])));
        }
        capture(&window, &frame, "review");
    }
    let place = h.ui.place.borrow().page.clone();
    // The test peer closes after a complete load. An explicit refresh sees
    // EOF and must suppress current evidence even before the failure arrives.
    h.refresh.emit_clicked();
    assert!(h.ui.record.borrow().refreshing && !h.ui.record.borrow().reviewed());
    h.settle();
    assert!(h.ui.record.borrow().disconnected && !h.ui.record.borrow().accepted());
    capture(&window, &frame, "disconnected");
    h.pair.replace(Some(Wire::paired(second)));
    h.refresh.emit_clicked();
    h.settle();
    let after = h.ui.record.borrow().clone();
    assert_eq!(after.status(), expected);
    assert_eq!(after.events, before.events);
    assert_eq!(h.ui.place.borrow().page, place);
    if env("MC_CLOCK") == "1" {
        assert_eq!(after.view.unwrap().budget.wait_left_ms + 1000, v.budget.wait_left_ms);
    }
    h.stop();
    window.close();
}
