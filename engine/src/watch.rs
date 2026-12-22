//! Follows what the sensor really did in each frame. The camera reports neither of these:
//! - which exposure a frame was taken with: a new gain arrives one frame before a new exposure time, and the delay
//!   varies by a frame. Contrast scales with the exposure, so the ratio to the frames before the change gives it away.
//! - the black level: the sensor measures it again after every change and lands up to a step off, differently for each
//!   colour. Dark areas before and after the change show the new one at once.
use crate::auto::Shot;
const NX: usize = 24;
const NY: usize = 16;
const N: usize = NX * NY;
const GROUPS: usize = 16; // groups of four neighbouring pixels per block and kind of row
/// Average level of the four colour sites in every block; NaN where something clips
pub type Look = Vec<[f32; 4]>;
pub fn look(raw: &[u8]) -> Look {
    let word = |i: usize| {
        let w = &raw[i / 3 * 4..][..4];
        (w[i % 3] as u32) << 2 | (w[3] >> (2 * (i % 3))) as u32 & 3
    };
    let byte = |b: usize| {
        let (k, j) = (b / 5 * 4, b % 5);
        if j < 4 { word(k + j) >> 2 } else { (0..4).fold(0, |a, n| a | (word(k + n) & 3) << (2 * n)) }
    };
    (0..N)
        .map(|b| {
            let (bx, by) = (b % NX, b / NX);
            let (mut s, mut top) = ([0u32; 4], 0);
            for g in 0..GROUPS * 2 {
                let y = by * 88 + 8 + g / 2 * 10 % 80 + (g & 1); // even and odd rows in turn
                let o = y * 2612 + (bx * 21 + 1 + g / 2 * 7 % 20) * 5;
                let low = byte(o + 4);
                for x in 0..4 {
                    let v = byte(o + x) << 2 | low >> (2 * x) & 3;
                    s[(g & 1) * 2 + (x & 1)] += v;
                    top = top.max(v);
                }
            }
            if top > 1000 { [f32::NAN; 4] } else { s.map(|v| v as f32 / (GROUPS * 2) as f32) }
        })
        .collect()
}
pub struct Watch {
    pub now: Shot,
    pub next: Option<(Shot, u32)>,
    before: Look,
    before_shot: Shot,
    before_black: [f32; 4],
    mean: Look,
    n: f32,
}
const SETTLE: f32 = 8.0;
fn strength(s: Shot) -> f32 {
    s.ms * s.gain
}
impl Watch {
    pub fn new(now: Shot) -> Watch {
        Watch { now, next: None, before: vec![], before_shot: now, before_black: [0.0; 4], mean: vec![], n: 0.0 }
    }
    pub fn settled(&self) -> bool {
        self.next.is_none() && (self.before.is_empty() || self.n >= SETTLE)
    }
    pub fn frame(&mut self, new: Look, black: &mut [f32; 4]) -> Shot {
        let was = self.now;
        if let Some((want, age)) = self.next {
            let (reference, taken) =
                if self.before.is_empty() || self.n >= SETTLE { (&self.mean, was) } else { (&self.before, self.before_shot) };
            let mid = Shot { ms: was.ms, gain: want.gain };
            let r = contrast(reference, &new);
            self.now = if age >= 5 {
                want
            } else if let Some(r) = r {
                let miss = |s: Shot| (r / (strength(s) / strength(taken))).ln().abs();
                [mid, want].into_iter().fold(was, |b, s| if miss(s) < miss(b) - 0.01 { s } else { b })
            } else {
                match age {
                    0..=1 => was,
                    2 => mid,
                    _ => want,
                }
            }; // nothing to see: go by the usual delay
            self.next = if self.now.ms == want.ms && self.now.gain == want.gain { None } else { Some((want, age + 1)) };
        }
        if self.now.ms != was.ms || self.now.gain != was.gain {
            // keep the last steady view as the reference, also through the frame in between
            if self.n >= SETTLE || self.before.is_empty() {
                self.before = std::mem::take(&mut self.mean);
                self.before_shot = was;
                self.before_black = *black;
            }
            self.n = 0.0;
        }
        if self.n == 0.0 || self.mean.len() != N {
            self.mean = new;
        } else {
            let k = 1.0 / (self.n + 1.0).min(16.0);
            for (m, v) in self.mean.iter_mut().zip(&new) {
                for i in 0..4 {
                    m[i] = if m[i].is_finite() { m[i] + (v[i] - m[i]) * k } else { v[i] };
                }
            }
        }
        self.n += 1.0;
        if self.n <= SETTLE && !self.before.is_empty() {
            for (i, b) in black.iter_mut().enumerate() {
                if let Some(v) = dark_end(&self.before, &self.mean, i, self.before_black[i]) {
                    *b = v;
                }
            }
        }
        self.now
    }
}
/// How much stronger the contrast between areas is in `y` than in `x`
fn contrast(x: &Look, y: &Look) -> Option<f32> {
    let s = |v: &[f32; 4]| v.iter().sum::<f32>() / 4.0;
    let p: Vec<(f32, f32)> = x.iter().zip(y).map(|(a, b)| (s(a), s(b))).filter(|p| p.0.is_finite() && p.1.is_finite()).collect();
    let n = p.len() as f32;
    if n < 20.0 {
        return None;
    }
    let (mx, my) = p.iter().fold((0.0, 0.0), |s, p| (s.0 + p.0 / n, s.1 + p.1 / n));
    let (xx, xy) = p.iter().fold((0.0, 0.0), |s, p| (s.0 + (p.0 - mx).powi(2), s.1 + (p.0 - mx) * (p.1 - my)));
    (xx / n > 0.5 && xy > 0.0).then(|| xy / xx)
}
/// Where the level that used to be `black` is now, from a line through the dark areas of one colour site
fn dark_end(x: &Look, y: &Look, site: usize, black: f32) -> Option<f32> {
    let mut p: Vec<(f32, f32)> =
        x.iter().zip(y).map(|(a, b)| (a[site] - black, b[site] - black)).filter(|p| p.0.is_finite() && p.1.is_finite()).collect();
    let mut line = (0.0, 0.0);
    for _ in 0..4 {
        let (mut w, mut sx, mut sy, mut xx, mut xy) = (0.0f32, 0.0f32, 0.0f32, 0.0f32, 0.0f32);
        for &(a, b) in &p {
            let k = 1.0 / (1.0 + a.max(0.0)).powi(2);
            w += k;
            sx += k * a;
            sy += k * b;
            xx += k * a * a;
            xy += k * a * b;
        }
        let d = w * xx - sx * sx;
        if p.len() < 30 || d < 1e-3 * w * w {
            return None;
        }
        let slope = (w * xy - sx * sy) / d;
        line = ((sy - slope * sx) / w, slope);
        // drop what changed for other reasons (movement, lamps)
        let off = |q: &(f32, f32)| (q.1 - line.0 - line.1 * q.0).abs() / (1.0 + q.0.max(0.0)).sqrt();
        let mut o: Vec<f32> = p.iter().map(off).collect();
        let m = o.len() / 2;
        let lim = 3.0 * *o.select_nth_unstable_by(m, f32::total_cmp).1 + 0.02;
        p.retain(|q| off(q) < lim);
    }
    (line.0.abs() < 2.5).then_some(black + line.0)
}
#[cfg(test)]
mod tests {
    use super::*;
    fn scene(s: Shot, black: [f32; 4], seed: &mut u32) -> Look {
        let mut noise = || {
            *seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
            (*seed >> 8) as f32 / (1u32 << 24) as f32 - 0.5
        };
        (0..N)
            .map(|b| {
                std::array::from_fn(|i| {
                    let l = ((b % 40) as f32 / 40.0).powi(3) * 60.0 * strength(s) / 132.0;
                    black[i] + l + noise() * (0.1 + l * 0.01).sqrt()
                })
            })
            .collect()
    }
    /// Every order and delay the camera was seen to use, with a new black level on each change
    #[test]
    fn follows_exposure_and_black() {
        let mut seed = 1;
        let shot = |ms, gain| Shot { ms, gain };
        for (a, b) in [
            (shot(33.0, 4.0), shot(16.667, 2.0)),
            (shot(16.667, 1.98), shot(33.0, 4.0)),
            (shot(33.0, 2.0), shot(16.667, 3.2)),
            (shot(33.0, 4.0), shot(8.333, 1.98)),
            (shot(33.0, 2.0), shot(33.0, 3.0)),
        ] {
            for (gain_at, ms_at) in [(2, 3), (3, 4), (3, 3), (2, 2)] {
                let b0 = [42.0, 42.9, 41.8, 42.8];
                let b1 = [43.0, 42.3, 42.4, 41.9];
                let mut w = Watch::new(a);
                let mut black = b0;
                for _ in 0..12 {
                    w.frame(scene(a, b0, &mut seed), &mut black);
                }
                w.next = Some((b, 0));
                for f in 0..12 {
                    let real = Shot { ms: if f >= ms_at { b.ms } else { a.ms }, gain: if f >= gain_at { b.gain } else { a.gain } };
                    let bl = if f >= gain_at { b1 } else { b0 };
                    let got = w.frame(scene(real, bl, &mut seed), &mut black);
                    assert!((strength(got) / strength(real) - 1.0).abs() < 0.01, "{a:?} to {b:?}, frame {f}: took {got:?} for {real:?}");
                    for i in 0..4 {
                        assert!((black[i] - bl[i]).abs() < 0.2, "{a:?} to {b:?}, frame {f}: black {black:?}, really {bl:?}");
                    }
                }
            }
        }
    }
}
