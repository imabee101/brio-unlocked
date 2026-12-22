use std::{env, fs, path::Path, process::Command};
fn main() {
    println!("cargo:rerun-if-changed=shaders");
    let out = env::var("OUT_DIR").unwrap();
    for f in fs::read_dir("shaders").unwrap() {
        let f = f.unwrap().path();
        if f.extension().is_some_and(|e| e == "comp") {
            let to = Path::new(&out).join(f.file_stem().unwrap()).with_extension("spv");
            let ok = Command::new("glslc")
                .args(["-std=460core", "--target-env=vulkan1.3", "-O"])
                .arg(&f)
                .arg("-o")
                .arg(&to)
                .status()
                .expect("glslc (package shaderc) is needed")
                .success();
            assert!(ok, "shader {} does not compile", f.display());
        }
    }
}
