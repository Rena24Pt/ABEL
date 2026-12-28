//! Soft round lights added into a picture by hand: thousands of them a picture cost less than a
//! millisecond this way, and several times that as cairo gradients.

const PARTS: usize = 256;

/// How bright a light is from its middle out to its edge.
pub struct Stamp(Vec<u16>);

impl Stamp {
    fn of(light: impl Fn(f64) -> f64) -> Stamp {
        Stamp((0..PARTS).map(|n| (light((n as f64 / PARTS as f64).sqrt()) * 256.0) as u16).collect())
    }

    /// A small bright middle in a wide glow.
    pub fn glow() -> Stamp {
        Stamp::of(|far| match far {
            far if far < 0.12 => 1.0 - far / 0.12 * 0.25,
            far if far < 0.4 => 0.75 - (far - 0.12) / 0.28 * 0.55,
            far => 0.2 * ((1.0 - far) / 0.6).powf(1.4),
        })
    }

    /// Round and even: it can be a pixel or two wide and does not flicker as it moves.
    pub fn dot() -> Stamp {
        Stamp::of(|far| (1.0 - far * far).powi(4))
    }
}

/// A picture as cairo's ARGB32 takes it (blue, green, red, alpha), every pixel opaque.
pub struct Picture {
    pub wide: usize,
    pub high: usize,
    pub pixels: Vec<u8>,
}

impl Picture {
    pub fn new(wide: usize, high: usize, ground: (u8, u8, u8)) -> Picture {
        Picture { wide, high, pixels: [ground.2, ground.1, ground.0, 255].repeat(wide * high) }
    }

    /// The same picture so many times larger, softly, cut to this size.
    pub fn stretched(&self, times: usize, wide: usize, high: usize) -> Picture {
        let mut pixels = vec![0u8; wide * high * 4];
        if self.wide < 2 || self.high < 2 || wide == 0 {
            return Picture { wide, high, pixels };
        }
        // How much of the second of two neighbours each place between them takes, of 256.
        let parts: Vec<u16> = (0..times).map(|n| ((2 * n + 1) * 128 / times) as u16).collect();
        let mix = |a: u8, b: u8, part: u16| ((u16::from(a) * (256 - part) + u16::from(b) * part) >> 8) as u8;
        // Each row is stretched sideways once, and the rows between two of those are mixed from them whole.
        let across = |row: usize, to: &mut Vec<u8>| {
            to.clear();
            for two in self.pixels[row * self.wide * 4..(row + 1) * self.wide * 4].windows(8).step_by(4) {
                for &part in &parts {
                    to.extend([mix(two[0], two[4], part), mix(two[1], two[5], part), mix(two[2], two[6], part), 255]);
                }
            }
            to.resize(to.len().max(wide * 4), 255);
        };
        let (mut upper, mut lower) = (Vec::new(), Vec::new());
        across(0, &mut lower);
        for (row, line) in pixels.chunks_exact_mut(wide * 4).enumerate() {
            if row % times == 0 {
                std::mem::swap(&mut upper, &mut lower);
                across((row / times + 1).min(self.high - 1), &mut lower);
            }
            let part = parts[row % times];
            for ((to, a), b) in line.iter_mut().zip(&upper).zip(&lower) {
                *to = mix(*a, *b, part);
            }
        }
        Picture { wide, high, pixels }
    }

    /// Add a light. What would be brighter than white is white, what lies outside is left out.
    pub fn add(&mut self, stamp: &Stamp, (x, y): (f64, f64), radius: f64, colour: (f64, f64, f64), strength: f64) {
        if !(x.is_finite() && y.is_finite() && radius.is_finite() && radius > 0.0 && strength > 0.0) {
            return;
        }
        let reach = |middle: f64, radius: f64, end: usize| ((middle - radius).floor().max(0.0) as usize).min(end)..((middle + radius).ceil().max(0.0) as usize).min(end);
        let light = [colour.2, colour.1, colour.0].map(|one| (one * strength * 255.0) as u32);
        let parts = (PARTS as f64 / (radius * radius)) as f32;
        for row in reach(y, radius, self.high) {
            let down = row as f64 + 0.5 - y;
            let columns = reach(x, (radius * radius - down * down).max(0.0).sqrt(), self.wide);
            let down = down as f32;
            let line = &mut self.pixels[(row * self.wide + columns.start) * 4..(row * self.wide + columns.end) * 4];
            for (pixel, column) in line.as_chunks_mut::<4>().0.iter_mut().zip(columns.clone()) {
                let along = (column as f64 + 0.5 - x) as f32;
                let Some(&part) = stamp.0.get(((along * along + down * down) * parts) as usize) else { continue };
                for (one, more) in pixel.iter_mut().zip(light) {
                    *one = one.saturating_add(((more * u32::from(part)) >> 8).min(255) as u8);
                }
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sum(picture: &Picture) -> u64 {
        picture.pixels.as_chunks::<4>().0.iter().map(|pixel| u64::from(pixel[1])).sum()
    }

    #[test]
    fn a_light_is_added_and_never_more_than_white() {
        let (mut picture, dot) = (Picture::new(21, 21, (0, 0, 0)), Stamp::dot());
        picture.add(&dot, (10.5, 10.5), 6.0, (0.0, 0.3, 0.0), 1.0);
        let once = sum(&picture);
        picture.add(&dot, (10.5, 10.5), 6.0, (0.0, 0.3, 0.0), 1.0);
        assert!(once > 0 && sum(&picture) == once * 2);
        for _ in 0..20 {
            picture.add(&dot, (10.5, 10.5), 6.0, (0.0, 0.3, 0.0), 1.0);
        }
        let middle = (10 * 21 + 10) * 4;
        assert_eq!(picture.pixels[middle..middle + 4], [0, 255, 0, 255]);
        assert_eq!(picture.pixels[..4], [0, 0, 0, 255]);
    }

    #[test]
    fn what_lies_outside_is_left_out() {
        let (mut picture, glow) = (Picture::new(20, 10, (0, 0, 0)), Stamp::glow());
        for far in [(-50.0, 5.0), (90.0, 5.0), (5.0, -50.0), (5.0, 90.0), (f64::NAN, 5.0), (f64::INFINITY, 5.0)] {
            picture.add(&glow, far, 8.0, (1.0, 1.0, 1.0), 1.0);
        }
        picture.add(&glow, (5.0, 5.0), 0.0, (1.0, 1.0, 1.0), 1.0);
        picture.add(&glow, (5.0, 5.0), f64::NAN, (1.0, 1.0, 1.0), 1.0);
        assert_eq!(sum(&picture), 0);
        for corner in [(0.0, 0.0), (20.0, 0.0), (0.0, 10.0), (20.0, 10.0)] {
            picture.add(&glow, corner, 6.0, (1.0, 1.0, 1.0), 1.0);
        }
        picture.add(&glow, (10.0, 5.0), 500.0, (1.0, 1.0, 1.0), 1.0); // larger than the picture
        assert!(picture.pixels.as_chunks::<4>().0.iter().all(|pixel| pixel[1] > 0 && pixel[3] == 255));
        Picture::new(0, 0, (0, 0, 0)).add(&glow, (0.0, 0.0), 5.0, (1.0, 1.0, 1.0), 1.0);
    }

    #[test]
    fn a_stretched_picture_is_the_same_one_larger_and_soft() {
        let mut small = Picture::new(6, 5, (10, 20, 30));
        assert!(small.stretched(4, 20, 16).pixels.as_chunks::<4>().0.iter().all(|pixel| pixel.iter().zip([30u8, 20, 10, 255]).all(|(is, was)| is.abs_diff(was) <= 1)));
        small.pixels[(2 * 6 + 2) * 4 + 1] = 220;
        let large = small.stretched(4, 20, 16);
        assert_eq!((large.wide, large.high, large.pixels.len()), (20, 16, 20 * 16 * 4));
        let green = |x: usize, y: usize| large.pixels[(y * 20 + x) * 4 + 1];
        assert!(green(8, 8) > 150 && green(10, 8) < green(8, 8) && green(10, 8) > green(11, 8) && green(0, 0) <= 20);
        assert_eq!(small.stretched(3, 0, 0).pixels.len(), 0);
        assert_eq!(Picture::new(1, 1, (0, 0, 0)).stretched(4, 4, 4).pixels.len(), 64);
    }

    #[test]
    fn a_small_dot_is_as_bright_wherever_it_stands_between_pixels() {
        let dot = Stamp::dot();
        let all: Vec<u64> = (0..8).map(|n| {
            let mut picture = Picture::new(20, 20, (0, 0, 0));
            picture.add(&dot, (10.0 + f64::from(n) / 8.0, 10.0 + f64::from(n) / 5.0), 2.0, (1.0, 1.0, 1.0), 0.8);
            sum(&picture)
        }).collect();
        let (least, most) = (*all.iter().min().unwrap() as f64, *all.iter().max().unwrap() as f64);
        assert!(most / least < 1.15, "{all:?}");
    }
}
