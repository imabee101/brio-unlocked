mod auto;
mod cuda;
mod gpu;
mod video;
mod watch;
use auto::{Auto, Shot, TILES};
use gpu::{Gpu, Kind, Stage};
use std::{
    fs, io,
    sync::atomic::{AtomicBool, Ordering},
    time::{Duration, Instant},
};
use watch::Watch;
type R<T> = Result<T, Box<dyn std::error::Error>>;
const OUT: usize = 1920 * 1080 * 2;
const W: u64 = 2088;
const H: u64 = 1438;
const Q: u64 = 1044 * 719;
static STOP: AtomicBool = AtomicBool::new(false);
extern "C" fn on_signal(_: i32) {
    STOP.store(true, Ordering::Relaxed);
}

macro_rules! spv {
    ($n:literal) => {
        include_bytes!(concat!(env!("OUT_DIR"), "/", $n, ".spv"))
    };
}
/// White-balanced camera colours to Rec.709 (rows sum to 1), measured against 87 colours of a calibrated phone screen, twice
const COLOUR: [[f32; 3]; 3] = [[2.2119, -1.2184, 0.0065], [-0.3539, 1.7135, -0.3596], [-0.1419, -0.9238, 2.0657]];

pub struct Engine {
    g: Gpu,
    dark: usize,
    serial: Option<String>,
    params: usize,
    upload: usize,
    out: usize,
    stats: usize,
    rgb: usize,
    frame: u64,
    pub nmax: f32,
    pub vivid: f32,
    pub local: f32,
    pub sharp: f32,
    pub denoise: f32,
    pub chroma: f32,
    pub target: f32,
    still: f32,
    lo: f32,
    hi: f32,
    /** test: exposure jumps by this factor, which nobody should see */
    wobble: Option<f32>,
}
impl Engine {
    fn new() -> R<Engine> {
        let mut g = Gpu::new()?;
        let px = W * H * 16;
        let params = g.add(32 * 4, Kind::Upload)?;
        let upload = g.add(video::RAW as u64, Kind::Upload)?;
        let inp = g.add(video::RAW as u64, Kind::Device)?;
        let cur = g.add(Q * 16, Kind::Device)?;
        let (h0, h1) = (g.add(Q * 16, Kind::Device)?, g.add(Q * 16, Kind::Device)?);
        let (n0, n1) = (g.add(Q * 4, Kind::Device)?, g.add(Q * 4, Kind::Device)?);
        let pyr = g.add(261 * 179 * 8, Kind::Device)?;
        let mv = g.add((33 * 23 + 66 * 45) * 8, Kind::Device)?;
        let green = g.add(W * H * 4, Kind::Device)?;
        let (a, b) = (g.add(px, Kind::Device)?, g.add(px, Kind::Device)?);
        let low = g.add(261 * 179 * 3 * 16, Kind::Device)?;
        let rgb = g.add(1920 * 1080 * 16, Kind::Device)?;
        let out = g.add(OUT as u64, Kind::Read)?;
        let stats = g.add(TILES as u64 * 48, Kind::Read)?;
        let d = |w: u64, h: u64, l: u64| [w.div_ceil(l) as u32, h.div_ceil(l) as u32];
        let s = |name, spv, groups, steps| Stage { name, spv, groups, steps };
        let stages = [
            s("unpack", spv!("unpack") as &[u8], d(1044, 719, 8), 1),
            s("hot", spv!("hot"), d(1044, 719, 8), 1),
            s("rows", spv!("rows"), d(1044, 719, 8), 2),
            s("pyramid", spv!("pyr"), d(261, 179, 8), 1),
            s("align", spv!("align"), d(66, 45, 4), 2),
            s("merge", spv!("merge"), d(1044, 719, 8), 1),
            s("defects", spv!("hot2"), d(1044, 719, 8), 1),
            s("green", spv!("green"), d(W, H, 8), 1),
            s("colour", spv!("colour"), d(W, H, 8), 1),
            s("denoise", spv!("wavelet"), d(W, H, 8), 17),
            s("tone", spv!("tone"), d(261, 179, 8), 3),
            s("final", spv!("final"), d(1920, 1080, 8), 1),
            s("output", spv!("output"), d(960, 1080, 8), 1),
            s("stats", spv!("stats"), d(64, 36, 4), 1),
        ];
        let dark = g.add(Q * 32, Kind::Device)?;
        let acc = g.add(px * 3 / 2, Kind::Device)?;
        let table = |h0, h1, n0, n1| vec![params, inp, cur, h0, h1, n0, n1, pyr, mv, green, a, b, low, rgb, out, stats, dark, acc];
        g.record(&stages, &[table(h0, h1, n0, n1), table(h1, h0, n1, n0)], &[(upload, inp)])?;
        g.fill(dark, &vec![0; Q as usize * 32])?;
        Ok(Engine {
            g,
            dark,
            serial: None,
            params,
            upload,
            out,
            stats,
            rgb,
            frame: 0,
            nmax: 48.0,
            vivid: 0.45,
            local: 0.45,
            sharp: 0.8,
            denoise: 1.6,
            chroma: 1.6,
            target: 0.2,
            still: 0.1,
            lo: 1.25,
            hi: 1.8,
            wobble: None,
        })
    }
    /// Loads the fixed pattern of this very sensor, once per camera
    fn know(&mut self, serial: &str) -> R<()> {
        if self.serial.as_deref() == Some(serial) {
            return Ok(());
        }
        let d = fs::read(dark_file(serial)).ok().filter(|d| d.len() as u64 == Q * 32);
        self.g.fill(self.dark, d.as_deref().unwrap_or(&vec![0; Q as usize * 32]))?;
        if d.is_none() {
            eprintln!("no fixed-pattern map for this camera yet: the picture gets cleaner after brio-live --learn-dark");
        }
        self.serial = Some(serial.into());
        Ok(())
    }
    fn load(&self, raw: &[u8]) {
        unsafe { std::ptr::copy_nonoverlapping(raw.as_ptr(), self.g.bufs[self.upload].ptr, video::RAW) }
    }
    fn process(&mut self, shot: Shot, auto: &Auto) -> R<()> {
        let (na, nb) = shot.noise();
        let (wr, wb, wg) = auto.gains();
        let c = COLOUR;
        // green is the reference; if its own gain is above 1 (very warm light) it goes into the display gain
        let k = auto.black;
        let p: [f32; 32] = [
            shot.scale(),
            na,
            nb,
            if self.frame == 0 { 0.0 } else { 1.0 },
            k[0],
            k[1],
            k[2],
            k[3],
            wr / wg,
            wb / wg,
            auto.key,
            self.nmax,
            c[0][0],
            c[0][1],
            c[0][2],
            self.vivid,
            c[1][0],
            c[1][1],
            c[1][2],
            self.local,
            c[2][0],
            c[2][1],
            c[2][2],
            self.sharp,
            self.denoise,
            self.chroma,
            self.target,
            (self.frame % 1024) as f32,
            ((shot.gain - 1.0) / 3.0).clamp(-0.17, 1.0),
            self.still,
            self.lo,
            self.hi,
        ];
        unsafe { std::ptr::copy_nonoverlapping(p.as_ptr(), self.g.bufs[self.params].ptr as *mut f32, 32) };
        self.g.run((self.frame & 1) as usize)?;
        self.frame += 1;
        Ok(())
    }
    fn picture(&self) -> &[u8] {
        unsafe { std::slice::from_raw_parts(self.g.bufs[self.out].ptr, OUT) }
    }
    fn stats(&self) -> &[[f32; 4]] {
        unsafe { std::slice::from_raw_parts(self.g.bufs[self.stats].ptr as *const [f32; 4], TILES * 3) }
    }
}
fn dark_file(serial: &str) -> String {
    format!("{}/.local/share/brio-live/dark-{serial}.bin", std::env::var("HOME").unwrap_or_default())
}
fn camera() -> io::Result<video::Found> {
    video::find_camera().ok_or_else(|| io::Error::new(io::ErrorKind::NotFound, "no Logitech Brio is connected"))
}
/// Opens the camera and waits until the sensor runs in its fast mode
fn start(path: &str, shot: Shot) -> io::Result<video::Camera> {
    let mut cam = video::Camera::open(path)?;
    cam.start()?;
    let stock = || io::Error::other("the camera is not sending raw video: is the Brio Unlocked firmware installed?");
    cam.next(4000, |_| ()).map_err(|e| if e.kind() == io::ErrorKind::TimedOut { stock() } else { e })?;
    cam.fast()?;
    cam.expose(shot.ms, shot.gain)?;
    let mut whole = 0;
    for _ in 0..12 {
        whole += cam.next(2000, |_| ())?.2.is_some() as u32;
    }
    if whole == 0 {
        return Err(stock());
    }
    Ok(cam)
}
/// One raw frame as 10-bit pixels, on the CPU (only used for learning)
fn decode(raw: &[u8], out: &mut [f64]) {
    let word = |i: usize| {
        let w = &raw[i / 3 * 4..][..4];
        (w[i % 3] as u32) << 2 | (w[3] >> (2 * (i % 3))) as u32 & 3
    };
    for y in 0..H as usize {
        for g in 0..W as usize / 4 {
            let o = y * 2612 + g * 5; // byte position in the camera's link stream; 5 bytes come from 4 words
            let byte = |b: usize| {
                let (k, j) = (b / 5 * 4, b % 5);
                if j < 4 { word(k + j) >> 2 } else { (0..4).fold(0, |a, n| a | (word(k + n) & 3) << (2 * n)) }
            };
            let low = byte(o + 4);
            for x in 0..4 {
                out[y * W as usize + g * 4 + x] += (byte(o + x) << 2 | low >> (2 * x) & 3) as f64;
            }
        }
    }
}
/// The sensor's own pattern differs from pixel to pixel but averages to nothing over a small area. Where it does not, a lamp
/// was bright enough to be seen: only the level of the surroundings goes in there, or the lamp's shape would be subtracted from
/// every picture. (Not zero: half a step off is a coloured patch in the dark.) Returns the share left out.
fn leave_out_light(map: &mut [f32]) -> f32 {
    const X: usize = 1044;
    let y_max = map.len() / X;
    let sums = |v: &dyn Fn(usize) -> f64| {
        let mut t = vec![0f64; (X + 1) * (y_max + 1)];
        for y in 0..y_max {
            let mut r = 0.0;
            for x in 0..X {
                r += v(y * X + x);
                t[(y + 1) * (X + 1) + x + 1] = t[y * (X + 1) + x + 1] + r;
            }
        }
        t
    };
    let mean = |t: &[f64], x: usize, y: usize, r: usize| {
        let (a, b, c, d) = (x.saturating_sub(r), y.saturating_sub(r), (x + r + 1).min(X), (y + r + 1).min(y_max));
        (t[d * (X + 1) + c] - t[b * (X + 1) + c] - t[d * (X + 1) + a] + t[b * (X + 1) + a]) / ((c - a) * (d - b)) as f64
    };
    let t = sums(&|i| map[i].clamp(-3.0, 3.0) as f64); // single hot pixels must not count as light
    // against the wider surroundings, because the sensor's own black is not perfectly level across the picture
    let lit: Vec<bool> = (0..map.len())
        .map(|i| {
            let (x, y) = (i % X, i / X);
            let m = mean(&t, x, y, 3);
            m - mean(&t, x, y, 60) > 0.35 || m > 1.2
        })
        .collect();
    let t = sums(&|i| lit[i] as u8 as f64);
    let out: Vec<bool> = (0..map.len()).map(|i| mean(&t, i % X, i / X, 10) > 0.0).collect();
    let (level, kept) = (sums(&|i| if out[i] { 0.0 } else { map[i].clamp(-3.0, 3.0) as f64 }), sums(&|i| !out[i] as u8 as f64));
    let mut n = 0;
    for (i, v) in map.iter_mut().enumerate().filter(|(i, _)| out[*i]) {
        let around = [20, 40, 80, 160, 1044].into_iter().map(|r| (mean(&level, i % X, i / X, r), mean(&kept, i % X, i / X, r)));
        *v = around.into_iter().find(|a| a.1 > 0.3).map_or(0.0, |a| (a.0 / a.1) as f32);
        n += 1;
    }
    n as f32 / map.len() as f32
}
/// Learns the sensor's own fixed pattern from exposures too short to see any light.
fn learn_dark() -> R<()> {
    let found = camera()?;
    let cam = start(&found.path, Shot { ms: 0.05, gain: 1.0 })?;
    let n = (W * H) as usize;
    let mut file = vec![0f32; n * 2];
    for (k, gain) in [1.0, 4.0].into_iter().enumerate() {
        cam.expose(0.05, gain)?;
        for _ in 0..15 {
            cam.next(2000, |_| ())?;
        }
        let frames: Vec<Vec<u8>> = (0..240).filter_map(|_| cam.next(2000, |d| d.to_vec()).ok()?.2).collect();
        let parts: Vec<Vec<f64>> = std::thread::scope(|s| {
            frames
                .chunks(frames.len().div_ceil(12))
                .map(|c| {
                    s.spawn(move || {
                        let mut a = vec![0f64; n];
                        c.iter().for_each(|f| decode(f, &mut a));
                        a
                    })
                })
                .collect::<Vec<_>>()
                .into_iter()
                .map(|h| h.join().unwrap())
                .collect()
        });
        let mean: Vec<f64> = (0..n).map(|i| parts.iter().map(|p| p[i]).sum::<f64>() / frames.len() as f64).collect();
        for site in 0..4usize {
            let at = |q: usize| {
                let (x, y) = (q % 1044 * 2 + (site & 1), q / 1044 * 2 + (site >> 1));
                y * W as usize + x
            };
            let mut v: Vec<f64> = (0..Q as usize).map(|q| mean[at(q)]).collect();
            let m = {
                let i = v.len() / 2;
                *v.select_nth_unstable_by(i, f64::total_cmp).1
            };
            if (m - 42.6).abs() > 3.0 {
                return Err(format!("black level {m:.1} is not plausible: too much light on the lens, try again in normal light").into());
            }
            let mut map: Vec<f32> = (0..Q as usize).map(|q| (mean[at(q)] - m) as f32).collect();
            let lit = leave_out_light(&mut map);
            for q in 0..Q as usize {
                file[k * n + q * 4 + site] = map[q];
            }
            if lit > 0.2 {
                return Err(format!("lamps cover {:.0}% of the view: point the camera somewhere darker and try again", lit * 100.0).into());
            }
            eprintln!("gain {gain}: site {site}, black {m:.2}, {} frames, {:.1}% left out because of lamps", frames.len(), lit * 100.0);
        }
    }
    let p = dark_file(&found.serial);
    fs::create_dir_all(std::path::Path::new(&p).parent().unwrap())?;
    fs::write(&p, file.iter().flat_map(|v| v.to_ne_bytes()).collect::<Vec<_>>())?;
    eprintln!("saved {p}");
    Ok(())
}
fn save(path: &str, yuyv: &[u8]) -> R<()> {
    let raw = format!("{path}.yuyv");
    fs::write(&raw, yuyv)?;
    let ok = std::process::Command::new("ffmpeg")
        .args([
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "yuyv422",
            "-s",
            "1920x1080",
            "-colorspace",
            "bt709",
            "-color_range",
            "tv",
            "-i",
            &raw,
            "-vf",
            "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
            path,
        ])
        .status()?
        .success();
    fs::remove_file(&raw)?;
    if ok { Ok(()) } else { Err("ffmpeg could not write the picture".into()) }
}
const HELP: &str = "\
brio-live: turns raw video from a Logitech Brio into the best 1080p picture it can give

  --service          run for good: feed the virtual webcam whenever an app watches it
  --learn-dark       learn this sensor's own fixed pattern (once per camera, 20 s; best with the lens covered)
                     --if-missing: only if there is no pattern for it yet
  --shot FILE.png    save one picture (with --seconds N)
  --sink /dev/videoN write to this virtual webcam, without the service

Look (the defaults are meant to be right)
  --vivid 0.45       colour strength            --local 0.45    lift of dark areas
  --sharp 0.8        sharpness                  --merge 48      most frames merged where nothing moves
  --denoise 1.6      noise filter, brightness   --chroma 1.6    noise filter, colour
  --mains 60         mains frequency, 50 or 60 Hz: keeps lamps from flickering

Development
  --file RAW.npy     process recorded frames (--ms, --gain, --loops, --serial, --out FILE.png, --cuda-check)
  --verbose          numbers every second       --test-exposure N   jump the exposure by a factor of N
  --name NAME        name of the virtual webcam (\"Brio Live\")
";
fn main() -> R<()> {
    let args: Vec<String> = std::env::args().collect();
    let flag = |n: &str| args.iter().any(|a| a == n);
    let val = |n: &str| args.iter().position(|a| a == n).and_then(|i| args.get(i + 1)).cloned();
    let num = |n: &str, d: f32| val(n).and_then(|v| v.parse().ok()).unwrap_or(d);
    for s in [libc::SIGINT, libc::SIGTERM] {
        unsafe { libc::signal(s, on_signal as *const () as usize) };
    }
    if flag("--help") || flag("-h") {
        print!("{HELP}");
        return Ok(());
    }
    if flag("--version") {
        println!("brio-live {}", env!("CARGO_PKG_VERSION"));
        return Ok(());
    }
    if num("--mains", 60.0) == 50.0 {
        auto::MAINS_50.store(true, Ordering::Relaxed);
    }
    if flag("--learn-dark") {
        if flag("--if-missing") && fs::exists(dark_file(&camera()?.serial))? {
            return Ok(());
        }
        return learn_dark();
    }
    let mut e = Engine::new()?;
    e.nmax = num("--merge", e.nmax);
    e.vivid = num("--vivid", e.vivid);
    e.local = num("--local", e.local);
    e.sharp = num("--sharp", e.sharp);
    e.denoise = num("--denoise", e.denoise);
    e.chroma = num("--chroma", e.chroma);
    e.still = num("--still", e.still);
    e.lo = num("--lo", e.lo);
    e.hi = num("--hi", e.hi);
    e.wobble = val("--test-exposure").and_then(|v| v.parse().ok());
    eprintln!("GPU: {}, ray tracing {}", e.g.name, if e.g.ray_tracing { "available" } else { "not available" });
    if let Some(f) = val("--file") {
        let d = fs::read(&f)?;
        let shot = Shot { ms: num("--ms", 33.0), gain: num("--gain", 4.0) };
        let mut a = Auto::new(shot);
        if let Some(c) = val("--serial").or_else(|| video::find_camera().map(|c| c.serial)) {
            e.know(&c)?;
        }
        let n = (d.len() - 128) / video::RAW;
        let loops = num("--loops", 1.0) as usize;
        for k in 0..n * loops {
            e.load(&d[128 + (k % n) * video::RAW..][..video::RAW]);
            e.process(shot, &a)?;
            a.update(e.stats(), shot.scale(), true);
        }
        let t = e.g.times();
        eprintln!(
            "{} frames, last one {:.2} ms: {}",
            n * loops,
            t.iter().map(|x| x.1).sum::<f32>(),
            t.iter().map(|x| format!("{} {:.2}", x.0, x.1)).collect::<Vec<_>>().join(", ")
        );
        eprintln!("{a:?}");
        if let Some(p) = val("--out") {
            save(&p, e.picture())?;
        }
        if flag("--cuda-check") {
            let b = &e.g.bufs[e.rgb];
            let seen = cuda::read_shared(e.g.export(e.rgb)?, b.alloc, b.size, 1 << 20)?;
            let f: Vec<f32> = seen.as_chunks::<4>().0.iter().map(|c| f32::from_ne_bytes(*c)).collect();
            // the same pixels through Vulkan's own output: luma of the top rows must agree
            let y = e.picture();
            let (mut worst, mut mean) = (0f32, 0f32);
            for i in 0..1900 {
                let p = &f[i * 4..];
                let l = 16.0 + 219.0 * (0.2126 * p[0] + 0.7152 * p[1] + 0.0722 * p[2]);
                worst = worst.max((l - y[i * 2] as f32).abs());
                mean += p[1];
            }
            eprintln!(
                "CUDA maps the same memory: mean green {:.3}, largest difference to the Vulkan output {:.1} of 255 (sharpening and dither included)",
                mean / 1900.0,
                worst
            );
        }
        return Ok(());
    }
    let verbose = flag("--verbose");
    if flag("--service") {
        return service(&mut e, &val("--name").unwrap_or("Brio Live".into()), verbose);
    }
    let seconds = num("--seconds", 0.0);
    let mut web = val("--sink").map(|p| video::Webcam::open(&p, 1920, 1080)).transpose()?;
    let t0 = Instant::now();
    live(
        &mut e,
        &mut Auto::new(Shot { ms: 33.0, gain: 4.0 }),
        web.as_mut(),
        |_| seconds == 0.0 || t0.elapsed().as_secs_f32() < seconds,
        verbose,
    )?;
    if let Some(p) = val("--shot") {
        save(&p, e.picture())?;
    }
    Ok(())
}

/// Runs for good: shows apps a normal webcam and turns the camera on only while one of them watches.
fn service(e: &mut Engine, name: &str, verbose: bool) -> R<()> {
    let black: Vec<u8> = [16u8, 128].repeat(OUT / 2);
    let mut told = false;
    let path = loop {
        if let Some(p) = video::Webcam::find(name) {
            break p;
        }
        if !told {
            eprintln!("waiting for the virtual webcam \"{name}\": is v4l2loopback loaded?");
            told = true;
        }
        if STOP.load(Ordering::Relaxed) {
            return Ok(());
        }
        std::thread::sleep(Duration::from_secs(1));
    };
    let mut web = video::Webcam::open(&path, 1920, 1080)?;
    web.send(&black)?; // from now on apps see a camera
    if let Some(c) = video::find_camera() {
        let _ = video::Camera::reset(&c.path);
    }
    let mut auto = Auto::new(Shot { ms: 33.0, gain: 4.0 });
    eprintln!("ready: {path}");
    let mut said = String::new();
    while !STOP.load(Ordering::Relaxed) {
        if !web.watched(500) {
            continue;
        }
        auto.restart();
        e.frame = 0;
        let mut seen = Instant::now();
        // a few seconds of patience: apps often open a camera twice in a row
        let r = live(
            e,
            &mut auto,
            Some(&mut web),
            |w| {
                if w.is_some_and(|w| w.watched(0)) {
                    seen = Instant::now();
                }
                seen.elapsed().as_secs() < 3
            },
            verbose,
        );
        match r {
            Ok(()) => said.clear(),
            Err(x) if x.downcast_ref::<io::Error>().is_none() => return Err(x), // the graphics driver gave up (sleep, update): start afresh
            Err(x) => {
                // unplugged, used by another app, restarting after sleep: keep the app alive and try again
                let x = x.to_string();
                if x != said {
                    eprintln!("camera: {x}; trying again");
                    said = x;
                }
                web.send(&black)?;
                std::thread::sleep(Duration::from_millis(300));
            }
        }
        let _ = web.send(&black);
    }
    Ok(())
}

fn live(
    e: &mut Engine,
    auto: &mut Auto,
    mut web: Option<&mut video::Webcam>,
    mut go: impl FnMut(Option<&mut video::Webcam>) -> bool,
    verbose: bool,
) -> R<()> {
    let t0 = Instant::now();
    let found = camera()?;
    e.know(&found.serial)?;
    let cam = start(&found.path, auto.want)?;
    let mut watch = Watch::new(auto.want);
    let (mut last, mut n, mut m, mut busy, mut worst, mut lost, mut bad, mut seq0) =
        (Instant::now(), 0u64, 0u64, 0f32, 0f32, 0u32, 0u32, None::<u32>);
    let mut delay = 0f64;
    while !STOP.load(Ordering::Relaxed) && go(web.as_deref_mut()) {
        let (seq, began, got) = cam.next(2000, |d| {
            e.load(d);
            watch::look(d)
        })?;
        if let Some(q) = seq0 {
            lost += seq.wrapping_sub(q).saturating_sub(1).min(100);
        }
        seq0 = Some(seq);
        let Some(q) = got else {
            bad += 1;
            continue;
        };
        let t = Instant::now();
        let now = watch.frame(q, &mut auto.black);
        e.process(now, auto)?;
        if let Some(w) = &web {
            w.send(e.picture())?;
        }
        delay += video::clock() - began;
        if n == 0 {
            eprintln!("camera on: picture after {:.1} s", t0.elapsed().as_secs_f32());
        }
        if e.wobble.is_some() {
            let y = e.picture();
            let m = y.iter().step_by(398).map(|&v| v as f32).sum::<f32>() / y.len().div_ceil(398) as f32;
            eprintln!(
                "W {n} {:.1} {:.2} next {:?} black {:.2?} out {m:.1} wb {:.2} {:.2}",
                now.ms,
                now.gain,
                watch.next.map(|x| x.1),
                auto.black,
                auto.wr,
                auto.wb
            );
        }
        let before = auto.want;
        auto.update(e.stats(), now.scale(), watch.settled());
        if let Some(k) = e.wobble
            && n % 45 == 44
            && watch.next.is_none()
        {
            auto.want = if (n / 45) & 1 == 0 { Auto::split(auto::FULL / k) } else { Auto::split(auto::FULL) };
        }
        if watch.next.is_some() {
            auto.want = before;
        } else if auto.want.ms != before.ms || auto.want.gain != before.gain {
            cam.expose(auto.want.ms, auto.want.gain)?;
            watch.next = Some((auto.want, 0));
        }
        let ms = t.elapsed().as_secs_f32() * 1000.0;
        busy += ms;
        worst = worst.max(ms);
        n += 1;
        m += 1;
        if verbose && last.elapsed().as_secs_f32() >= 1.0 {
            eprintln!(
                "{:.1} fps, {:.2} ms a frame (worst {:.2}), sent {:.1} ms after the frame began, lost {lost}, bad {bad} | {:.1} ms gain {:.2}, white {:.2}/{:.2}, key {:.4}, merged {:.1}, moving {:.0}%, clipped {:.1}%",
                m as f32 / last.elapsed().as_secs_f32(),
                busy / m as f32,
                worst,
                delay * 1000.0 / m as f64,
                now.ms,
                now.gain,
                auto.wr,
                auto.wb,
                auto.key,
                auto.depth,
                auto.motion * 100.0,
                auto.clipped * 100.0
            );
            last = Instant::now();
            m = 0;
            busy = 0.0;
            worst = 0.0;
            delay = 0.0;
        }
    }
    eprintln!("camera off: {n} frames in {:.1} s, lost {lost}, bad {bad}", t0.elapsed().as_secs_f32());
    Ok(())
}
#[cfg(test)]
mod tests {
    /// A lamp in view must not end up in the map, and single hot pixels must stay in it
    #[test]
    fn lamps_stay_out_of_the_fixed_pattern() {
        let mut seed = 7u32;
        let slope = |x: usize| -0.6 * x as f32 / 1044.0; // the black of a real sensor is not level
        let mut map: Vec<f32> = (0..1044 * 719)
            .map(|i| {
                seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
                ((seed >> 8) as f32 / (1u32 << 24) as f32 - 0.5) * 1.4 + slope(i % 1044)
            })
            .collect();
        for y in 100..112 {
            for x in 300..340 {
                map[y * 1044 + x] += 4.0;
            }
        }
        map[400 * 1044 + 700] = 60.0;
        let before = map.clone();
        let share = super::leave_out_light(&mut map);
        assert!((90..122).all(|y| (292..348).all(|x| (map[y * 1044 + x] - slope(x)).abs() < 0.1)), "lamp left in, or a step at its edge");
        assert_eq!(map[400 * 1044 + 700], 60.0);
        assert!(share < 0.01 && before.iter().zip(&map).filter(|(a, b)| a != b).count() < 7000, "too much left out: {share}");
    }
}
