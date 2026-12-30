"""Build both NativeShot workers from source in an x64 MSVC developer shell."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

SRC = Path(__file__).resolve().parent
FILES = ("atelier.exe", "gather.dll", "geometry.frag.spv", "geometry.vert.spv",
         "shade.spv", "shadow.vert.spv")


def program(path):
    hashes = [hashlib.sha256((path / name).read_bytes()).hexdigest() for name in FILES]
    return hashlib.sha256("".join(hashes).encode("ascii")).hexdigest()


def build(destination, ndk):
    if os.name != "nt" or not shutil.which("cl.exe"):
        raise SystemExit("Start an x64 Visual Studio developer shell on Windows.")
    if ndk:
        include = ndk / "toolchains/llvm/prebuilt/windows-x86_64/sysroot/usr/include"
        tools = ndk / "shader-tools/windows-x86_64"
    else:
        if not os.environ.get("VULKAN_SDK"):
            raise SystemExit("Set VULKAN_SDK or pass --ndk PATH.")
        sdk = Path(os.environ["VULKAN_SDK"]).resolve()
        include, tools = sdk / "Include", sdk / "Bin"
    compiler, validator = tools / "glslc.exe", tools / "spirv-val.exe"
    for file in (compiler, validator, include / "vulkan/vulkan_core.h"):
        if not file.is_file():
            raise SystemExit(f"Missing build input: {file}")
    if destination.exists():
        raise SystemExit("Choose a new output directory.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as folder:
        work = Path(folder)
        env = dict(os.environ, TEMP=folder, TMP=folder)
        env["INCLUDE"] = env.get("INCLUDE", "") + os.pathsep + str(include)

        def run(*args):
            subprocess.run(args, cwd=work, env=env, check=True)

        stage = work / "out"
        base = stage / "bin"
        base.mkdir(parents=True)
        run("cl.exe", "/nologo", "/LD", "/std:c++20", "/O2", "/fp:precise", "/MT",
            "/Fo:gather.obj", f"/Fe:{base / 'gather.dll'}", SRC / "gather.cpp",
            "/link", "/implib:gather.lib")
        for variant, source in (("bin", SRC), ("textured", SRC / "textured")):
            out = stage / variant
            if out != base:
                out.mkdir()
                shutil.copyfile(base / "gather.dll", out / "gather.dll")
            run("cl.exe", "/nologo", "/std:c++20", "/utf-8", "/EHsc", "/W4",
                "/MT", "/O2", "/permissive-", "/Fo:atelier.obj",
                f"/Fe:{out / 'atelier.exe'}", source / "atelier.cpp")
            for shader, target in (("geometry.vert", "geometry.vert.spv"),
                                   ("geometry.frag", "geometry.frag.spv"),
                                   ("shadow.vert", "shadow.vert.spv"),
                                   ("shade.comp", "shade.spv")):
                glsl = source / shader if shader.startswith("geometry.") else SRC / shader
                run(compiler, "-O", "--target-env=vulkan1.2", glsl, "-o", out / target)
                run(validator, "--target-env", "vulkan1.3", out / target)
            print(variant, program(out), flush=True)
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory for both complete builds")
    parser.add_argument("--ndk", type=Path, help="Use the Windows Android NDK toolchain assets")
    args = parser.parse_args()
    build(args.output.resolve(), args.ndk.resolve() if args.ndk else None)
