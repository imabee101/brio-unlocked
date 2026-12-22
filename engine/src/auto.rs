//! The automatic part: exposure, white balance and display brightness, like a phone's auto mode.
//! Works in scene units: 1.0 = one sensor step at 33 ms and gain 4, whatever the current exposure is.
use std::sync::atomic::{AtomicBool, Ordering};
pub const FULL: f32 = 132.0; // ms x gain that defines one scene unit
/// Mains frequency is 50 Hz instead of 60
pub static MAINS_50: AtomicBool = AtomicBool::new(false);
pub const TILES: usize = 64 * 36;
#[derive(Clone, Copy, Debug)]
pub struct Shot {
    pub ms: f32,
    pub gain: f32,
}
impl Shot {
    pub fn scale(self) -> f32 {
        FULL / (self.ms * self.gain)
    }
    /// Measured noise law of this sensor: variance = a * signal + b (sensor steps)
    pub fn noise(self) -> (f32, f32) {
        (0.129 * self.gain, 0.37 + 0.145 * self.gain * self.gain)
    }
}
/// Holds still through passing changes (a hand, someone walking by) and follows only those that stay.
#[derive(Debug, Default)]
pub struct Calm {
    wait: u32,
    on: bool,
}
impl Calm {
    /// `off`: how far away the goal is. Returns the share of the way to go in this frame.
    fn step(&mut self, off: f32, far: f32, speed: f32) -> f32 {
        if off > far {
            self.wait += 1
        } else {
            self.wait = self.wait.saturating_sub(2)
        }
        // a big change of light is followed sooner than a small one
        if self.wait as f32 * (off / far).min(6.0) > 45.0 {
            self.on = true
        }
        if off < far * 0.15 {
            self.on = false;
        }
        if self.on { speed } else { 0.0 }
    }
}
/// Usual black level of the four colour sites (green, red, blue, green), in sensor steps
const BLACK: [f32; 4] = [42.75, 42.55, 42.45, 42.7];
/// The sensor measures its black level again after every change of exposure and lands up to a step off, differently for each
/// colour.  In the dark a fraction of a step is a visible colour cast.  `seen`: average level per tile and site; `white`: red
/// and blue of white relative to green.  Two things are known: how far black usually strays, and that dim things have, on
/// average, the colour of the light.  So whatever looks like dim light is left alone, and only the rest counts as black.
fn black_level(seen: &[[f32; 4]], white: [f32; 2]) -> [f32; 4] {
    const STRAY: f32 = 0.5;
    let usual = (BLACK[0] + BLACK[3]) / 2.0;
    let mut g: Vec<f32> = seen.iter().map(|t| (t[0] + t[3]) / 2.0).collect();
    let darkest = *g.select_nth_unstable_by(seen.len() / 50, f32::total_cmp).1; // nothing is darker than black
    let green = darkest.clamp(usual - 2.5, usual + 0.12);
    let mut out = BLACK.map(|b| b + green - usual);
    for (site, w) in [(1, white[0]), (2, white[1])] {
        let (mut sum, mut n) = (0.0, 0.0);
        for t in seen {
            let light = ((t[0] + t[3]) / 2.0 - green).max(0.0) * w;
            // the brighter a tile, the more its own colour matters and the less it says about black
            let trust = 1.0 / (0.02 + (0.4 * light).powi(2));
            sum += trust * (t[site] - light - out[site]).clamp(-1.5, 1.5);
            n += trust;
        }
        out[site] += sum / (n + 100.0 / STRAY.powi(2)); // a hundred tiles count as one independent thing
    }
    // both greens see the same light, so their difference is all black
    let mut d: Vec<f32> = seen.iter().filter(|t| t[0] - green < 60.0).map(|t| t[0] - t[3]).collect();
    if d.len() > seen.len() / 20 {
        let m = d.len() / 2;
        let d = d.select_nth_unstable_by(m, f32::total_cmp).1.clamp(-2.0, 2.0);
        (out[0], out[3]) = (green + d / 2.0, green - d / 2.0);
    }
    out
}
/// Which of the tiles are white?  Rooms are full of things warmer than white (wood, skin, brick) and have few that are bluer,
/// so a bright, less warm surface wins over a large warm one. Light much bluer than daylight is possible (LEDs) but needs more proof.
fn white_point(tiles: &mut [[f32; 4]]) -> Option<(f32, f32)> {
    if tiles.len() < 12 {
        return None;
    }
    let k = tiles.len() * 9 / 10;
    let bright = tiles.select_nth_unstable_by(k, |a, b| a[3].total_cmp(&b[3])).1[3];
    for t in tiles.iter_mut() {
        t[2] *= (t[3] / bright).min(1.0).powi(2) * (-((-t[0] - 0.1).max(0.0) / 0.5).powi(2)).exp();
    }
    let all: f32 = tiles.iter().map(|t| t[2]).sum();
    if all < 3.0 {
        return None;
    }
    tiles.sort_unstable_by(|a, b| a[0].total_cmp(&b[0]));
    let mut sum = 0.0;
    let al = tiles.iter().find(|t| {
        sum += t[2];
        sum >= 0.5 * all
    })?[0];
    let (mut a, mut o, mut n) = (0.0, 0.0, 1e-6);
    for t in tiles.iter() {
        let w = t[2] * (-((t[0] - al) / 0.25).powi(2)).exp();
        a += w * t[0];
        o += w * t[1];
        n += w;
    }
    Some((a / n, o / n))
}
#[derive(Debug)]
pub struct Auto {
    pub want: Shot,
    pub wr: f32,
    pub wb: f32,
    pub key: f32,
    pub motion: f32,
    pub depth: f32,
    pub clipped: f32,
    pub black: [f32; 4],
    first: bool,
    age: u32,
    hold: u32,
    key_move: Calm,
    white_move: Calm,
}
const DAY: (f32, f32) = (-0.43, -0.51); // ln(red/green), ln(blue/green) of daylight white, measured from the phone screen
const WARM: (f32, f32) = (0.35, -1.55);
impl Auto {
    pub fn new(want: Shot) -> Auto {
        Auto {
            want,
            wr: 1.54,
            wb: 1.67,
            key: 0.01,
            motion: 0.0,
            depth: 1.0,
            clipped: 0.0,
            black: BLACK,
            first: true,
            age: 0,
            hold: 0,
            key_move: Calm::default(),
            white_move: Calm::default(),
        }
    }
    /// The camera was off for a while: jump to the right look at once instead of fading there
    pub fn restart(&mut self) {
        self.first = true;
        self.hold = 0;
    }
    pub fn split(total: f32) -> Shot {
        // Exposures that are whole flicker periods of lamps on the mains, wherever the light allows
        let t = total.clamp(0.02, FULL);
        let flick = if MAINS_50.load(Ordering::Relaxed) { 10.0 } else { 8.3333 };
        let ms = if t > 33.0 {
            if flick == 10.0 && t < 120.0 { 30.0 } else { 33.0 }
        } else if t > flick {
            2.0 * flick
        } else if t > flick / 2.0 {
            flick
        } else {
            t / 0.5
        };
        let gain = t / ms;
        Shot { ms, gain: gain.clamp(0.5, 4.0) }
    }
    /// `st`: per tile (r, g, b, clipped share) then (brightest, moving share, frames merged, 0), then the newest frame's four sites. `s`: scene scale of the frame.
    pub fn update(&mut self, st: &[[f32; 4]], s: f32, settled: bool) {
        let (a, b, c) = (&st[..TILES], &st[TILES..2 * TILES], &st[2 * TILES..]);
        let raw = c;
        let mut lum: Vec<(f32, f32)> = Vec::with_capacity(TILES);
        let (mut clip, mut wsum, mut lsum, mut mv, mut dp) = (0.0, 0.0, 0.0, 0.0, 0.0);
        let mut white: Vec<[f32; 4]> = vec![]; // tiles that could be white: place along the line from daylight to warm light, place across it, trust, brightness
        let dir = (WARM.0 - DAY.0, WARM.1 - DAY.1);
        let len = dir.0.hypot(dir.1);
        for (i, (t, u)) in a.iter().zip(b).enumerate() {
            let (x, y) = ((i % 64) as f32 / 63.0 - 0.5, (i / 64) as f32 / 35.0 - 0.5);
            let w = (-(x * x + y * y) * 3.0).exp(); // the middle counts more
            let l = (t[0] + 2.0 * t[1] + t[2]) * 0.25;
            let l = l * (1.0 - t[3]) + 960.0 * s * t[3];
            lum.push((l, w));
            clip += t[3] * w;
            wsum += w;
            mv += u[1];
            dp += u[2];
            lsum += w * (l.max(0.0) + 0.5).ln();
            // white balance: trust tiles whose colour could be white under some real light
            if t[3] < 0.05 && t[1] > 4.0 && t[0] > 0.5 && t[2] > 0.5 {
                let (p, q) = ((t[0] / t[1]).ln() - DAY.0, (t[2] / t[1]).ln() - DAY.1);
                let along = (p * dir.0 + q * dir.1) / len;
                let off = (p * dir.1 - q * dir.0) / len;
                let out = (along - along.clamp(-0.25, len)).abs();
                let c = (-(off / 0.16).powi(2) - (out / 0.15).powi(2)).exp() * (t[1] / (t[1] + 3.0));
                white.push([along, off, c, t[1]]);
            }
        }
        let n = TILES as f32;
        self.clipped = clip / wsum;
        self.motion += (mv / n - self.motion) * 0.2;
        self.depth = dp / n;
        // --- black level (right after a change of exposure the watch knows better)
        self.age = if self.first { 0 } else { self.age.saturating_add(1) };
        let k = if self.first {
            1.0
        } else if !settled {
            0.0
        } else if self.age < 12 {
            0.3
        } else {
            0.02
        };
        if k > 0.0 {
            let seen: Vec<[f32; 4]> = raw.iter().map(|t| std::array::from_fn(|i| t[i] / s + self.black[i])).collect();
            let goal = black_level(&seen, [1.0 / self.wr, 1.0 / self.wb]);
            for (b, g) in self.black.iter_mut().zip(goal) {
                *b += (g - *b) * k;
            }
        }
        // --- exposure: as much light as possible without losing highlights
        lum.sort_by(|p, q| p.0.total_cmp(&q.0));
        let mut acc = 0.0;
        let hi = lum
            .iter()
            .find(|v| {
                acc += v.1;
                acc > wsum * 0.96
            })
            .map_or(1.0, |v| v.0)
            / s;
        let mut f = (420.0 / hi.max(1.0)).min(8.0);
        if self.clipped > 0.03 {
            f = f.min(0.75);
        }
        let total = self.want.ms * self.want.gain;
        let next = (total * f).clamp(0.02, FULL);
        self.hold += 1;
        if self.hold > 6 && (next / total).log2().abs() > 0.3 {
            let step = (next / total).log2().clamp(-2.0, 2.0) * 0.8;
            self.want = Auto::split(total * step.exp2());
            self.hold = 0;
        }
        // --- white balance: keep some warmth of warm light, as phones do
        if let Some((al, of)) = white_point(&mut white) {
            let al = if al > 0.0 { al * 0.8 } else { al };
            let (lr, lb) = (DAY.0 + (al * dir.0 + of * dir.1 * 0.6) / len, DAY.1 + (al * dir.1 - of * dir.0 * 0.6) / len);
            let off = ((-lr).exp() / self.wr).ln().hypot(((-lb).exp() / self.wb).ln());
            let k = if self.age < 12 { 1.0 } else { self.white_move.step(off, 0.06, 0.03) }; // at the start black and white settle together
            self.wr *= ((-lr).exp() / self.wr).powf(k);
            self.wb *= ((-lb).exp() / self.wb).powf(k);
        }
        // --- display brightness: average to mid grey, but never lift bare noise into view
        let avg = (lsum / wsum).exp() - 0.5;
        let floor = 0.045;
        let key = (0.17 / avg.max(0.5).powf(0.9) / 1.2).min(floor);
        let k = if self.age < 12 { 1.0 } else { self.key_move.step((key / self.key).ln().abs(), 0.15, 0.05) };
        self.key *= (key / self.key).powf(k);
        self.first = false;
    }
    /// White balance gains with the smallest at 1, so clipped highlights stay white
    pub fn gains(&self) -> (f32, f32, f32) {
        let m = self.wr.min(self.wb).min(1.0);
        (self.wr / m, self.wb / m, 1.0 / m)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    /// (place along the line from daylight to warm light, brightness, number of tiles)
    fn white(areas: &[(f32, f32, usize)]) -> Option<f32> {
        let mut t: Vec<[f32; 4]> =
            areas.iter().flat_map(|&(at, light, n)| (0..n).map(move |i| [at + (i % 7) as f32 * 0.01 - 0.03, 0.0, 1.0, light])).collect();
        white_point(&mut t).map(|w| w.0)
    }
    #[test]
    fn wood_is_not_warm_light() {
        assert!(white(&[(0.0, 60.0, 900), (0.55, 25.0, 1100)]).unwrap() < 0.05, "a wooden table must not change the colours");
        assert!(white(&[(0.8, 60.0, 900), (1.2, 25.0, 1100)]).unwrap() > 0.7, "but a room in warm light is one");
    }
    #[test]
    fn blue_things_and_blue_light() {
        assert!(white(&[(0.0, 50.0, 800), (-0.6, 50.0, 800)]).unwrap() > -0.05, "a blue wall next to a white one");
        assert!(white(&[(-0.4, 50.0, 1500)]).unwrap() < -0.35, "everything is blue: it is the light");
    }
    #[test]
    fn nothing_white_changes_nothing() {
        assert_eq!(white(&[(0.0, 50.0, 5)]), None);
    }
    /// A dim room in daylight with things of many colours; the sensor's black is off by a different amount for every colour
    #[test]
    fn finds_black_without_anything_black() {
        for (stray, darkest, limit) in
            [([0.0; 4], 0.0, 0.2), ([0.3, -0.5, -0.8, 0.2], 0.0, 0.25), ([0.0; 4], 0.8, 0.2), ([0.1, 0.5, -0.6, 0.0], 0.8, 0.35)]
        {
            let real: [f32; 4] = std::array::from_fn(|i| BLACK[i] + stray[i]);
            let white = [0.65, 0.6];
            let seen: Vec<[f32; 4]> = (0..TILES)
                .map(|i| {
                    let light = darkest + ((i * 7919) % TILES) as f32 / TILES as f32 * 12.0;
                    let (r, b) = (1.0 + 0.3 * ((i / 64) as f32 * 1.7).sin(), 1.0 + 0.3 * ((i / 64) as f32 * 2.9).cos());
                    [real[0] + light, real[1] + light * white[0] * r, real[2] + light * white[1] * b, real[3] + light]
                })
                .collect();
            let got = black_level(&seen, white);
            for i in 0..4 {
                assert!((got[i] - real[i]).abs() < limit, "stray {stray:?}, darkest {darkest}: {got:?} instead of {real:?}");
            }
        }
    }
}
