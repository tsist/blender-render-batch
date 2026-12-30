# SPDX-License-Identifier: GPL-3.0-or-later
"""Create the single Blender extension from a reviewed source checkout."""
import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parent
ADDON = ROOT / "runtime/tools/render_batch_workflow_addon"
SKILL = ROOT / "skills/blender-render-batch"


def sources(folder):
    for path in sorted(folder.rglob("*")):
        if path.is_symlink() or getattr(path, "is_junction", lambda: False)():
            raise ValueError(f"Linked path in package: {path}")
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        yield path


def build(output):
    version = tomllib.loads((ADDON / "blender_manifest.toml").read_text("utf-8"))["version"]
    subprocess.run([sys.executable, "-B", str(ADDON / "native_shot/kernel/src/verify.py")], check=True)
    files = {p.relative_to(ADDON).as_posix(): p for p in sources(ADDON)}
    files.update({p.relative_to(ROOT).as_posix(): p for p in sources(SKILL)})
    files["NOTICE.md"] = ROOT / "NOTICE.md"
    files["tests/native_smoke.py"] = ROOT / "tests/native_smoke.py"
    for name, path in files.items():
        if name == "LICENSE" or name.startswith("_ui_kit/icons/") and path.suffix == ".png":
            continue
        if path.suffix in {".py", ".toml", ".md", ".cpp", ".inl", ".glsl", ".comp", ".vert", ".frag", ".yaml", ".json"}:
            path.read_text("utf-8")
            continue
        if name.startswith("native_shot/kernel/") and path.suffix in {".exe", ".dll", ".spv"}:
            continue
        raise ValueError(f"Unexpected file in release: {name}")
    output.mkdir(parents=True, exist_ok=True)
    dest = output / f"render-batch-native-{version}.zip"
    with zipfile.ZipFile(dest, "x") as archive:
        for name, path in sorted(files.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100755 if name.endswith(".exe") else 0o100644) << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
    line = f"{hashlib.sha256(dest.read_bytes()).hexdigest()}  {dest.name}\n"
    with (output / "SHA256SUMS").open("x", encoding="ascii", newline="\n") as stream:
        stream.write(line)
    print(line, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="Use an empty release directory")
    build(parser.parse_args().output.resolve())
