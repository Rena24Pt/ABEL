//! The two pictures on the server page: the map of the model's experts and the bars of tokens
//! per request. The core sends the numbers (`Block::numbers`); here they are drawn.
//!
//! The numbers are kept beside the widgets, so that a page that is looked at again every few
//! seconds only has its pictures redrawn, without the page being built anew.

use std::cell::RefCell;
use std::f64::consts::PI;

use gtk::glib;
use gtk::prelude::*;
use gtk4 as gtk;

const MAP_HEIGHT: i32 = 168;
const CHART_HEIGHT: i32 = 120;

#[derive(Default)]
struct Shown {
    map: Vec<Vec<f32>>,
    chart: Vec<Vec<f32>>,
    areas: Vec<glib::WeakRef<gtk::DrawingArea>>,
}

thread_local! {
    static SHOWN: RefCell<Shown> = RefCell::new(Shown::default());
}

/// How many cells stand in a row so that `cells` six-sided cells fill a field of this size, and
/// each cell's radius: the fewest columns whose rows still fit the height.
pub fn field(cells: usize, width: f64, height: f64) -> (usize, f64) {
    if cells == 0 || width <= 0.0 || height <= 0.0 {
        return (0, 0.0);
    }
    for columns in 1..=cells {
        let radius = width / (3f64.sqrt() * (columns as f64 + 0.5));
        let rows = cells.div_ceil(columns);
        if 1.5 * radius * rows as f64 + 0.5 * radius <= height {
            return (columns, radius);
        }
    }
    (cells, width / (3f64.sqrt() * (cells as f64 + 0.5)))
}

/// A cell's colour: where the expert lives (0: graphics memory; above: outside it), how often it was
/// looked up lately (0 to 1), and whether it is looked up now. Outside the card and in use: ember.
pub fn shade(place: f32, warm: f32, now: bool) -> (f64, f64, f64) {
    let warm = f64::from(warm.clamp(0.0, 1.0)).sqrt(); // the quiet ones still tell apart
    let mix = |from: (f64, f64, f64), to: (f64, f64, f64)| (from.0 + (to.0 - from.0) * warm, from.1 + (to.1 - from.1) * warm, from.2 + (to.2 - from.2) * warm);
    if place >= 0.5 {
        if now {
            return (0.96, 0.45, 0.20);
        }
        return mix((0.21, 0.17, 0.15), (0.72, 0.52, 0.34));
    }
    mix((0.15, 0.17, 0.21), (0.50, 0.56, 0.66))
}

/// The bars' heights as shares of the tallest (0 to 1), per list.
pub fn heights(lists: &[Vec<f32>]) -> Vec<Vec<f64>> {
    let most = lists.iter().flatten().filter(|n| n.is_finite()).fold(0f32, |most, n| most.max(*n));
    lists.iter().map(|list| list.iter().map(|n| if most > 0.0 && n.is_finite() { f64::from((n / most).clamp(0.0, 1.0)) } else { 0.0 }).collect()).collect()
}

/// New numbers for a picture ("map" or "chart"): kept, and whatever shows them is drawn again.
pub fn set(look: &str, numbers: &[Vec<f32>]) {
    SHOWN.with(|shown| {
        let mut shown = shown.borrow_mut();
        match look {
            "map" => shown.map = numbers.to_vec(),
            _ => shown.chart = numbers.to_vec(),
        }
        shown.areas.retain(|area| area.upgrade().is_some());
        for area in shown.areas.iter().filter_map(glib::WeakRef::upgrade) {
            area.queue_draw();
        }
    });
}

/// The picture itself. It draws whatever numbers are kept for it at the time.
pub fn area(look: &str) -> gtk::DrawingArea {
    let area = gtk::DrawingArea::new();
    area.set_hexpand(true);
    area.add_css_class("abel-meter-level"); // its colour is the brain's
    let map = look == "map";
    area.set_content_height(if map { MAP_HEIGHT } else { CHART_HEIGHT });
    area.set_draw_func(move |area, cr, width, height| {
        let accent = area.color();
        SHOWN.with(|shown| {
            let shown = shown.borrow();
            if map {
                draw_map(cr, &shown.map, f64::from(width), f64::from(height));
            } else {
                draw_chart(cr, &shown.chart, f64::from(width), f64::from(height), (f64::from(accent.red()), f64::from(accent.green()), f64::from(accent.blue())));
            }
        });
    });
    SHOWN.with(|shown| shown.borrow_mut().areas.push(area.downgrade()));
    area
}

fn draw_map(cr: &gtk::cairo::Context, numbers: &[Vec<f32>], width: f64, height: f64) {
    let Some(places) = numbers.first() else { return };
    let (columns, radius) = field(places.len(), width, height);
    if columns == 0 {
        return;
    }
    let at = |list: usize, cell: usize| numbers.get(list).and_then(|list| list.get(cell)).copied().unwrap_or(0.0);
    let (across, down) = (3f64.sqrt() * radius, 1.5 * radius);
    let rows = places.len().div_ceil(columns);
    let top = (height - (down * rows as f64 + 0.5 * radius)) / 2.0 + radius;
    for cell in 0..places.len() {
        let (row, column) = (cell / columns, cell % columns);
        let x = across * (column as f64 + 0.5 + if row % 2 == 1 { 0.5 } else { 0.0 });
        let y = top + down * row as f64;
        let (r, g, b) = shade(at(0, cell), at(1, cell), at(2, cell) > 0.5);
        cr.set_source_rgb(r, g, b);
        for corner in 0..6 {
            let angle = PI / 3.0 * f64::from(corner) + PI / 6.0;
            let (px, py) = (x + radius * 0.9 * angle.cos(), y + radius * 0.9 * angle.sin());
            if corner == 0 {
                cr.move_to(px, py);
            } else {
                cr.line_to(px, py);
            }
        }
        cr.close_path();
        let _ = cr.fill();
    }
}

fn draw_chart(cr: &gtk::cairo::Context, numbers: &[Vec<f32>], width: f64, height: f64, accent: (f64, f64, f64)) {
    let tall = heights(numbers);
    let count = tall.iter().map(Vec::len).max().unwrap_or(0);
    if count == 0 {
        return;
    }
    let slot = (width / count as f64).min(44.0);
    let bar = (slot * 0.36).max(2.0);
    let left = width - slot * count as f64; // the newest stands at the right edge
    for (list, heights) in tall.iter().enumerate().take(2) {
        if list == 0 {
            cr.set_source_rgb(0.42, 0.45, 0.52);
        } else {
            cr.set_source_rgb(accent.0, accent.1, accent.2);
        }
        for (place, share) in heights.iter().enumerate() {
            let tall = (share * (height - 4.0)).max(if *share > 0.0 { 2.0 } else { 0.0 });
            cr.rectangle(left + slot * place as f64 + bar * list as f64 + slot * 0.1, height - tall, bar - 1.0, tall);
        }
        let _ = cr.fill();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_cells_fill_the_field_without_leaving_it() {
        let (columns, radius) = field(576, 600.0, 168.0);
        let rows = 576usize.div_ceil(columns);
        assert!(columns > 20 && radius > 3.0);
        assert!(1.5 * radius * rows as f64 + 0.5 * radius <= 168.0);
        assert!(3f64.sqrt() * radius * (columns as f64 + 0.5) <= 600.0 + 1e-6);
        let (fewer, _) = field(576, 600.0, 400.0);
        assert!(fewer < columns); // a taller field: bigger cells
        assert_eq!(field(0, 600.0, 168.0), (0, 0.0));
        assert_eq!(field(10, 0.0, 168.0), (0, 0.0));
    }

    #[test]
    fn a_cell_is_brighter_the_more_it_was_used_and_ember_when_used_off_the_card() {
        let sum = |c: (f64, f64, f64)| c.0 + c.1 + c.2;
        assert!(sum(shade(0.0, 0.0, false)) < sum(shade(0.0, 0.3, false)) && sum(shade(0.0, 0.3, false)) < sum(shade(0.0, 1.0, false)));
        assert_eq!(shade(0.0, 0.5, true), shade(0.0, 0.5, false)); // on the card: brightness says it
        assert_eq!(shade(2.0, 0.1, true), (0.96, 0.45, 0.20));
        let (card, memory) = (shade(0.0, 1.0, false), shade(2.0, 1.0, false));
        assert!(memory.0 > memory.2 && card.2 > card.0); // warm outside the card, cool on it
        assert_eq!(shade(0.0, 7.0, false), shade(0.0, 1.0, false));
    }

    #[test]
    fn bars_are_measured_against_the_tallest_of_all_lists() {
        assert_eq!(heights(&[vec![50.0, 100.0], vec![200.0, 0.0]]), vec![vec![0.25, 0.5], vec![1.0, 0.0]]);
        assert_eq!(heights(&[vec![0.0], vec![]]), vec![vec![0.0], vec![]]);
        assert_eq!(heights(&[vec![f32::NAN, 4.0]]), vec![vec![0.0, 1.0]]);
    }
}
