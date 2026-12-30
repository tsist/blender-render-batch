"""Check release bytes, optionally comparing a fresh build without running it."""
import argparse
import hashlib
from pathlib import Path

from build import FILES, SRC

PROGRAMS = {
    "bin": "94c7dff00690a52a9f68a514a25b79a215535dc1ed4abcabacc5d7b875370faa",
    "textured": "4619a09503cdc501ccc12c6882d9433b91776888484808c8ad289bfba108e707",
}
SHARED = {"gather.dll", "shadow.vert.spv", "shade.spv"}

# Offsets of the COFF and IMAGE_DEBUG_DIRECTORY timestamps in these specific
# MSVC release files. Check every other byte, including the section layout.
TIMESTAMPS = {
    ("bin", "atelier.exe"): (0x108, 0x46F04),
    ("textured", "atelier.exe"): (0x108, 0x46F34),
    ("bin", "gather.dll"): (0x100, 0x15104),
    ("textured", "gather.dll"): (0x100, 0x15104),
}


def verify(root, candidate):
    for variant, expected in PROGRAMS.items():
        release = {}
        for name in FILES:
            path = root / variant / name
            if variant == "textured" and name in SHARED and not path.exists():
                path = root / "bin" / name
            release[name] = path.read_bytes()
        hashes = "".join(hashlib.sha256(data).hexdigest() for data in release.values())
        if hashlib.sha256(hashes.encode("ascii")).hexdigest() != expected:
            raise SystemExit(f"Release identity mismatch: {variant}")
        print(f"{variant}: release identity verified")
        if candidate is None:
            continue
        for name, original in release.items():
            path = candidate / variant / name
            rebuilt = bytearray(path.read_bytes())
            pair = TIMESTAMPS.get((variant, name))
            if pair and len(rebuilt) == len(original):
                a, b = pair
                if rebuilt[a:a+4] != rebuilt[b:b+4]:
                    raise SystemExit(f"Inconsistent MSVC timestamps: {path}")
                for i in pair:
                    rebuilt[i:i+4] = original[i:i+4]
            if rebuilt != original:
                raise SystemExit(f"Rebuild differs beyond MSVC timestamps: {path}")
        print(f"{variant}: all six rebuilt files match apart from any PE timestamps")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", nargs="?", type=Path, help="Output directory of build.py")
    parser.add_argument("--release", type=Path, default=SRC.parent, help="Release kernel root")
    args = parser.parse_args()
    verify(args.release, args.candidate)
