//! Proof that CUDA can work on the engine's own buffers: maps one and compares what CUDA sees.
use std::ffi::{CString, c_void};
type R<T> = Result<T, Box<dyn std::error::Error>>;
#[repr(C)]
struct HandleDesc {
    kind: u32,
    _p: u32,
    fd: i32,
    _u: [u32; 3],
    size: u64,
    flags: u32,
    _r: [u32; 17],
}
#[repr(C)]
struct BufDesc {
    offset: u64,
    size: u64,
    flags: u32,
    _r: [u32; 17],
}
/// Reads `n` bytes from the exported memory `fd` through CUDA. CUDA takes ownership of `fd`.
pub fn read_shared(fd: i32, alloc: u64, size: u64, n: usize) -> R<Vec<u8>> {
    unsafe {
        let lib = libc::dlopen(c"libcuda.so.1".as_ptr(), libc::RTLD_NOW);
        if lib.is_null() {
            return Err("libcuda.so.1 not found".into());
        }
        let sym = |n: &str| {
            let c = CString::new(n).unwrap();
            let p = libc::dlsym(lib, c.as_ptr());
            assert!(!p.is_null(), "{n} missing");
            p
        };
        macro_rules! cu { ($name:literal, ($($t:ty),*), $($a:expr),*) => {{ let f: extern "C" fn($($t),*) -> i32 = std::mem::transmute(sym($name)); let r = f($($a),*); if r != 0 { return Err(format!("{} failed: {r}", $name).into()); } }} }
        let (mut dev, mut ctx, mut ext, mut ptr) = (0i32, std::ptr::null_mut::<c_void>(), std::ptr::null_mut::<c_void>(), 0u64);
        cu!("cuInit", (u32), 0);
        cu!("cuDeviceGet", (*mut i32, i32), &mut dev, 0);
        cu!("cuCtxCreate_v2", (*mut *mut c_void, u32, i32), &mut ctx, 0, dev);
        let h = HandleDesc { kind: 1, _p: 0, fd, _u: [0; 3], size: alloc, flags: 1, _r: [0; 17] };
        cu!("cuImportExternalMemory", (*mut *mut c_void, *const HandleDesc), &mut ext, &h);
        let b = BufDesc { offset: 0, size, flags: 0, _r: [0; 17] };
        cu!("cuExternalMemoryGetMappedBuffer", (*mut u64, *mut c_void, *const BufDesc), &mut ptr, ext, &b);
        let mut out = vec![0u8; n];
        cu!("cuMemcpyDtoH_v2", (*mut c_void, u64, usize), out.as_mut_ptr() as *mut c_void, ptr, n);
        cu!("cuDestroyExternalMemory", (*mut c_void), ext);
        cu!("cuCtxDestroy_v2", (*mut c_void), ctx);
        Ok(out)
    }
}
