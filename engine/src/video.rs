//! The two Linux video devices: raw frames in from the camera, finished frames out to the virtual webcam.
use libc::{c_ulong, c_void};
use std::{ffi::CString, io};
type R<T> = io::Result<T>;
const fn ioc(dir: u64, ty: u8, nr: u64, size: u64) -> c_ulong {
    dir << 30 | size << 16 | (ty as u64) << 8 | nr
}
fn ctl<T>(fd: i32, req: c_ulong, arg: &mut T) -> R<()> {
    loop {
        if unsafe { libc::ioctl(fd, req, arg as *mut T) } == 0 {
            return Ok(());
        }
        let e = io::Error::last_os_error();
        if e.kind() != io::ErrorKind::Interrupted {
            return Err(e);
        }
    }
}
fn open(path: &str) -> R<i32> {
    let c = CString::new(path).unwrap();
    let fd = unsafe { libc::open(c.as_ptr(), libc::O_RDWR | libc::O_CLOEXEC) };
    if fd < 0 { Err(io::Error::last_os_error()) } else { Ok(fd) }
}
#[repr(C, align(8))]
struct Fmt([u32; 52]);
#[repr(C)]
struct Parm([u32; 51]);
#[repr(C)]
#[derive(Default)]
struct VBuf {
    index: u32,
    kind: u32,
    used: u32,
    flags: u32,
    field: u32,
    _p: u32,
    sec: i64,
    usec: i64,
    tc: [u32; 4],
    seq: u32,
    memory: u32,
    offset: u64,
    length: u32,
    r2: u32,
    fd: i32,
    _e: u32,
}
#[repr(C)]
struct Xu {
    unit: u8,
    sel: u8,
    query: u8,
    size: u16,
    data: *mut u8,
}
const S_FMT: c_ulong = ioc(3, b'V', 5, 208);
const S_PARM: c_ulong = ioc(3, b'V', 22, 204);
fn set_format(fd: i32, kind: u32, w: u32, h: u32, four: &[u8; 4], stride: u32, size: u32) -> R<u32> {
    let mut f = Fmt([0; 52]);
    f.0[0] = kind;
    f.0[2..14].copy_from_slice(&[w, h, u32::from_le_bytes(*four), 1, stride, size, 3, 0, 0, 2, 2, 1]); // rec709, limited range
    ctl(fd, S_FMT, &mut f)?;
    if f.0[2] != w || f.0[3] != h || f.0[4] != u32::from_le_bytes(*four) {
        return Err(io::Error::other("format not accepted"));
    }
    Ok(f.0[7])
}

/// A connected Brio: its video device and its serial number (every sensor has its own fixed pattern)
pub struct Found {
    pub path: String,
    pub serial: String,
}
/// Looks for the camera every time it is needed, so any USB port and any replug works
pub fn find_camera() -> Option<Found> {
    let mut all: Vec<_> = std::fs::read_dir("/sys/class/video4linux")
        .ok()?
        .flatten()
        .filter_map(|d| {
            let read = |p: &str| std::fs::read_to_string(d.path().join(p)).ok().map(|s| s.trim().to_string());
            // device = the USB interface, its parent = the camera itself
            let brio = read("device/../idVendor")? == "046d" && read("device/../idProduct")? == "085e" && read("index")? == "0";
            let first = read("device/bInterfaceNumber")? == "00"; // interface 0 is the colour camera, the next one infrared
            (brio && first).then(|| Found {
                path: format!("/dev/{}", d.file_name().to_string_lossy()),
                serial: read("device/../serial").unwrap_or_default().chars().filter(char::is_ascii_alphanumeric).collect(),
            })
        })
        .collect();
    all.sort_by(|a, b| a.path.cmp(&b.path));
    all.into_iter().next()
}

/// Raw frames from the Brio Unlocked firmware.
pub struct Camera {
    fd: i32,
    maps: Vec<(*mut u8, usize)>,
}
pub const RAW: usize = 2088 * 1440 * 4 / 3;
impl Camera {
    pub fn open(path: &str) -> R<Camera> {
        let fd = open(path)?;
        let c = Camera { fd, maps: vec![] };
        // the camera falls back to "slow down in the dark" after every restart; off, so other apps get full speed too
        let _ = ctl(fd, ioc(3, b'V', 28, 8), &mut [0x009a_0903u32, 0]);
        c.xu(13, 0x01, &mut [1])?; // the camera's own raw switch, widened by our firmware
        Ok(c)
    }
    fn xu(&self, sel: u8, query: u8, d: &mut [u8]) -> R<()> {
        ctl(self.fd, ioc(3, b'u', 0x21, 16), &mut Xu { unit: 9, sel, query, size: d.len() as u16, data: d.as_mut_ptr() })
    }
    /// Back to normal video for other apps, in case an earlier run was killed
    pub fn reset(path: &str) -> R<()> {
        let c = Camera { fd: open(path)?, maps: vec![] };
        c.xu(13, 1, &mut [0])
    }
    pub fn rd(&self, reg: u16) -> R<u16> {
        self.xu(5, 1, &mut reg.to_le_bytes())?;
        let mut v = [0; 2];
        self.xu(6, 0x81, &mut v)?;
        Ok(u16::from_le_bytes(v))
    }
    pub fn wr(&self, reg: u16, v: u16) -> R<()> {
        self.xu(5, 1, &mut reg.to_le_bytes())?;
        self.xu(6, 1, &mut v.to_le_bytes())
    }
    pub fn start(&mut self) -> R<()> {
        // a camera that offers only raw video calls it by its name, the others pass it off as a normal mode
        set_format(self.fd, 1, 1920, 1080, b"GR16", 0, 0).or_else(|_| set_format(self.fd, 1, 1920, 1080, b"YUYV", 0, 0))?;
        let mut p = Parm([0; 51]);
        p.0[0] = 1;
        p.0[3] = 1;
        p.0[4] = 30;
        ctl(self.fd, S_PARM, &mut p)?;
        let mut rq = [6u32, 1, 1, 0, 0];
        ctl(self.fd, ioc(3, b'V', 8, 20), &mut rq)?;
        for i in 0..rq[0] {
            let mut b = VBuf { index: i, kind: 1, memory: 1, ..Default::default() };
            ctl(self.fd, ioc(3, b'V', 9, 88), &mut b)?;
            let m = unsafe {
                libc::mmap(
                    std::ptr::null_mut(),
                    b.length as usize,
                    libc::PROT_READ | libc::PROT_WRITE,
                    libc::MAP_SHARED,
                    self.fd,
                    (b.offset & 0xffff_ffff) as i64,
                )
            };
            if m == libc::MAP_FAILED {
                return Err(io::Error::last_os_error());
            }
            self.maps.push((m as *mut u8, b.length as usize));
            ctl(self.fd, ioc(3, b'V', 15, 88), &mut b)?;
        }
        ctl(self.fd, ioc(1, b'V', 18, 4), &mut 1i32)?;
        Ok(())
    }
    /// Sensor in its fast 2x2 mode at 30 frames/s, exposure under our control.
    pub fn fast(&self) -> R<()> {
        self.wr(0x2000, 1920)?;
        self.wr(0x2002, 1440)?;
        self.wr(0x2020, 30 << 8)?;
        self.wr(0x2014, 1)?;
        let a = self.rd(0x5002)?;
        self.wr(0x5002, a & !15)
    }
    pub fn expose(&self, ms: f32, gain: f32) -> R<()> {
        let us = (ms * 1000.0) as u32;
        self.wr(0x500c, (us >> 16) as u16)?;
        self.wr(0x500e, us as u16)?;
        self.wr(0x5006, (gain * 2.0 * 256.0) as u16)
    }
    /// Next frame, handed to `f` while it is still in the driver's buffer. Returns (driver sequence number, time the frame began in seconds, whole frame).
    pub fn next<T>(&self, wait_ms: i32, f: impl FnOnce(&[u8]) -> T) -> R<(u32, f64, Option<T>)> {
        let mut p = libc::pollfd { fd: self.fd, events: libc::POLLIN, revents: 0 };
        if unsafe { libc::poll(&mut p, 1, wait_ms) } <= 0 {
            return Err(io::Error::new(io::ErrorKind::TimedOut, "no frame from the camera"));
        }
        let mut b = VBuf { kind: 1, memory: 1, ..Default::default() };
        ctl(self.fd, ioc(3, b'V', 17, 88), &mut b)?;
        let d = unsafe { std::slice::from_raw_parts(self.maps[b.index as usize].0, b.used as usize) };
        let r = (d.len() == RAW).then(|| f(d));
        let (seq, at) = (b.seq, b.sec as f64 + b.usec as f64 * 1e-6);
        ctl(self.fd, ioc(3, b'V', 15, 88), &mut b)?;
        Ok((seq, at, r))
    }
}
/// The clock that frame times are given in
pub fn clock() -> f64 {
    let mut t = libc::timespec { tv_sec: 0, tv_nsec: 0 };
    unsafe { libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut t) };
    t.tv_sec as f64 + t.tv_nsec as f64 * 1e-9
}
impl Drop for Camera {
    fn drop(&mut self) {
        if self.maps.is_empty() {
            let _ = self.xu(13, 1, &mut [0]);
            unsafe { libc::close(self.fd) };
            return;
        }
        // Stopping at full speed makes the camera restart itself, so slow the sensor down first
        let _ = self.wr(0x2014, 0);
        let _ = self.wr(0x2020, 5 << 8);
        let a = self.rd(0x5002).unwrap_or(0x220);
        let _ = self.wr(0x5002, a & !15 | 12);
        std::thread::sleep(std::time::Duration::from_millis(400));
        let _ = ctl(self.fd, ioc(1, b'V', 19, 4), &mut 1i32);
        for &(m, n) in &self.maps {
            unsafe { libc::munmap(m as *mut c_void, n) };
        }
        let _ = self.xu(13, 1, &mut [0]);
        unsafe { libc::close(self.fd) };
    }
}

/// Virtual webcam (v4l2loopback)
pub struct Webcam {
    fd: i32,
    watched: bool,
}
impl Webcam {
    pub fn open(path: &str, w: u32, h: u32) -> R<Webcam> {
        let fd = open(path)?;
        set_format(fd, 2, w, h, b"YUYV", w * 2, w * h * 2)?;
        let mut p = Parm([0; 51]);
        p.0[0] = 2;
        p.0[3] = 1;
        p.0[4] = 30;
        let _ = ctl(fd, S_PARM, &mut p);
        // the driver tells us when an app starts or stops watching (private event, first one sent at once)
        let mut s = [0x08E0_0001u32 + 0x0800_0000, 0, 1, 0, 0, 0, 0, 0];
        ctl(fd, ioc(1, b'V', 90, 32), &mut s)?;
        Ok(Webcam { fd, watched: false })
    }
    /// Device path of the virtual webcam with this name
    pub fn find(name: &str) -> Option<String> {
        std::fs::read_dir("/sys/class/video4linux")
            .ok()?
            .flatten()
            .find(|d| std::fs::read_to_string(d.path().join("name")).is_ok_and(|n| n.trim() == name))
            .map(|d| format!("/dev/{}", d.file_name().to_string_lossy()))
    }
    /// Is an app watching?  Waits up to `wait_ms` for a change.
    pub fn watched(&mut self, wait_ms: i32) -> bool {
        let mut p = libc::pollfd { fd: self.fd, events: libc::POLLPRI, revents: 0 };
        let mut wait = wait_ms;
        while unsafe { libc::poll(&mut p, 1, wait) } > 0 && p.revents & libc::POLLPRI != 0 {
            let mut e = [0u64; 17];
            if ctl(self.fd, ioc(2, b'V', 89, 136), &mut e).is_err() {
                break;
            }
            self.watched = e[1] as u32 != 0;
            wait = 0;
        }
        self.watched
    }
    pub fn send(&self, d: &[u8]) -> R<()> {
        let n = unsafe { libc::write(self.fd, d.as_ptr() as *const c_void, d.len()) };
        if n == d.len() as isize { Ok(()) } else { Err(io::Error::last_os_error()) }
    }
}
impl Drop for Webcam {
    fn drop(&mut self) {
        unsafe { libc::close(self.fd) };
    }
}
