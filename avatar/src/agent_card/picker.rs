//! A single on-demand snapshot. Only the core's opaque selection goes back on Start.

use super::{AgentCard, Place, choice, choose, flat, retext, sheet};
use crate::desk::{Ask, Origin, Worktree, Worktrees};
use gtk::prelude::*;
use gtk4 as gtk;
use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::atomic::{AtomicU64, Ordering};

static NEXT: AtomicU64 = AtomicU64::new(1);

pub(super) struct Picker {
    pub root: gtk::Box,
    pub refresh: gtk::Button,
    pub status: gtk::Label,
    pub confirm: gtk::CheckButton,
    pub destination: gtk::Label,
    pub summary: gtk::ScrolledWindow,
    pub list: gtk::Box,
    scroll: gtk::ScrolledWindow,
    pending: Cell<Option<u64>>,
    selected: RefCell<Option<Worktree>>,
}

fn details(tree: &Worktree) -> String {
    let origin = match tree.origin {
        Origin::Created => "Created by ABEL",
        Origin::Adopted => "Adopted",
        Origin::Unknown if tree.selection.is_empty() => "Origin unknown",
        Origin::Unknown => "Needs adoption",
    };
    let state = match tree.modified {
        None => "Status unknown",
        Some(true) => "Modified",
        Some(false) => "Clean",
    };
    let mut lines = vec![tree.folder.clone(), format!("{state} · {origin}")];
    if !tree.terminals.is_empty() {
        lines.push(tree.terminals.join(", "));
    }
    if !tree.why.is_empty() {
        lines.push(tree.why.clone());
    }
    lines.join("\n")
}

fn destination(tree: &Worktree) -> String {
    format!("{}\n{}", tree.branch, tree.folder)
}

impl Picker {
    pub fn new() -> Self {
        let root = gtk::Box::new(gtk::Orientation::Vertical, 6);
        let bar = gtk::Box::new(gtk::Orientation::Horizontal, 8);
        let status = sheet::label("", "abel-sheet-name");
        status.set_hexpand(true);
        let refresh = flat("Refresh", "Check linked worktrees again");
        bar.append(&status);
        bar.append(&refresh);
        root.append(&bar);
        let list = gtk::Box::new(gtk::Orientation::Vertical, 4);
        let scroll = gtk::ScrolledWindow::new();
        scroll.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        scroll.set_propagate_natural_height(true);
        scroll.set_max_content_height(210);
        scroll.set_child(Some(&list));
        root.append(&scroll);
        let confirm = gtk::CheckButton::with_label("Adopt this worktree for protected agents");
        let destination = sheet::label("", "abel-choice-name");
        let summary = gtk::ScrolledWindow::new();
        summary.set_policy(gtk::PolicyType::Never, gtk::PolicyType::Automatic);
        summary.set_propagate_natural_height(true);
        summary.set_max_content_height(90);
        summary.set_child(Some(&destination));
        Self {
            root,
            refresh,
            status,
            confirm,
            destination,
            summary,
            list,
            scroll,
            pending: Cell::new(None),
            selected: RefCell::default(),
        }
    }

    pub fn reset(&self, message: &str) {
        self.pending.set(None);
        self.selected.take();
        self.confirm.set_active(false);
        self.refresh.set_sensitive(true);
        self.scroll.set_visible(false);
        while let Some(child) = self.list.first_child() {
            self.list.remove(&child);
        }
        retext(&self.status, message);
    }

    pub fn selected(&self) -> Option<Worktree> {
        self.selected.borrow().clone()
    }

    pub fn draw(&self, visible: bool, selected: Option<&Worktree>) {
        self.root.set_visible(visible);
        self.summary.set_visible(selected.is_some());
        self.confirm
            .set_visible(selected.is_some_and(|tree| tree.origin == Origin::Unknown));
        if let Some(tree) = selected {
            retext(&self.destination, &destination(tree));
        }
    }
}

impl AgentCard {
    pub(super) fn refresh(&self) {
        if self.place.get() != Place::Existing || self.asked.get() {
            return;
        }
        let Some(agent) = self
            .card
            .agents
            .get(self.agent.get())
            .filter(|a| a.why.is_empty())
        else {
            return self.picker.reset("Choose an available agent first.");
        };
        let request = NEXT.fetch_add(1, Ordering::Relaxed);
        self.picker.reset("Looking for worktrees…");
        self.picker.pending.set(Some(request));
        self.picker.refresh.set_sensitive(false);
        (self.send)(&Ask::AgentWorktrees {
            project: self.card.project,
            agent: agent.key.clone(),
            request,
        });
    }

    pub fn disconnected(&self) {
        if self.place.get() == Place::Existing {
            self.picker
                .reset("Connection lost. Refresh after reconnecting.");
            self.draw();
        }
    }

    pub fn worktrees(self: &Rc<Self>, reply: Worktrees) {
        if self.place.get() != Place::Existing
            || self.picker.pending.get() != Some(reply.request)
            || reply.project != self.card.project
            || self
                .card
                .agents
                .get(self.agent.get())
                .is_none_or(|agent| agent.key != reply.agent)
        {
            return;
        }
        if !reply.problem.is_empty() {
            self.picker.reset(&reply.problem);
        } else if reply.items.is_empty() {
            self.picker.reset("No linked worktrees in this repository.");
        } else {
            let status = if reply.more > 0 {
                format!("{} shown · {} more", reply.items.len(), reply.more)
            } else if reply.items.iter().all(|tree| tree.selection.is_empty()) {
                "No available worktrees".into()
            } else {
                "Choose a linked worktree".into()
            };
            self.picker.reset(&status);
            self.picker
                .scroll
                .set_min_content_height(if reply.items.len() > 1 { 160 } else { 88 });
            self.picker.scroll.set_visible(true);
            for (index, tree) in reply.items.into_iter().enumerate() {
                let name = if tree.detached {
                    "Detached HEAD"
                } else if tree.branch.is_empty() {
                    "Branch unavailable"
                } else {
                    &tree.branch
                };
                let available = !tree.selection.is_empty() && tree.why.is_empty();
                let button = choice(name, &details(&tree), available);
                self.picker.list.append(&button);
                let weak = Rc::downgrade(self);
                button.connect_clicked(move |button| {
                    let Some(card) = weak.upgrade() else { return };
                    if !available || card.asked.get() || button.parent().is_none() {
                        return;
                    }
                    card.picker.selected.replace(Some(tree.clone()));
                    card.picker.confirm.set_active(false);
                    let buttons: Vec<_> =
                        std::iter::successors(card.picker.list.first_child(), |child| {
                            child.next_sibling()
                        })
                        .filter_map(|child| child.downcast::<gtk::Button>().ok())
                        .collect();
                    choose(&buttons, index);
                    card.draw();
                });
            }
        }
        self.draw();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn shows_the_exact_selected_path_branch_and_status() {
        let tree = Worktree {
            branch: "abel/ci".into(),
            folder: "/state/worktrees/build  checks/ui".into(),
            detached: false,
            modified: Some(true),
            origin: Origin::Adopted,
            terminals: vec!["Shell (t2, open)".into()],
            selection: "123".into(),
            why: String::new(),
        };
        assert_eq!(
            destination(&tree),
            "abel/ci\n/state/worktrees/build  checks/ui"
        );
        assert_eq!(
            details(&tree),
            "/state/worktrees/build  checks/ui\nModified · Adopted\nShell (t2, open)"
        );
    }
}
