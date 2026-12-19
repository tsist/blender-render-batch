"""Usage: python tests/run_native_linux_still.py /absolute/path/to/portable/blender [--shared-cli path/to/cli.py]."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image, ImageStat


def check(binary, shared):
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        source = work / "sources"
        subprocess.run([str(binary), "-b", "--factory-startup", "--disable-autoexec", "--offline-mode",
                        "--threads", "1", "--python-exit-code", "49", "--python",
                        str(root / "examples/create_demo.py"), "--", str(source)], check=True)
        spec = json.loads((source/"render-request.json").read_text())
        shot = spec["shots"][0]  # The native demo saves this project in EEVEE.
        spec.update(shots=[shot], delivery=dict(width=128, height=128, samples=3, format="PNG", color="SDR"),
                    min_free_mb=0)
        shot.update(settings="cycles_cpu_still", frame_end=shot["frame_start"], device={"backend":"CPU"})
        manifest = work/"still.json"
        manifest.write_text(json.dumps(spec))
        options = ["--blender", str(binary), "--jobs-dir", str(work/"jobs")]
        if shared:
            cmd = [sys.executable, str(shared), *options, "render", "linux-still", "--render-batch-root", str(root)]
        else:
            cmd = [sys.executable, str(root/"batch_cli.py"), *options, "render", "batch", "submit", "--linux-cpu-still"]
        encoded = subprocess.check_output([*cmd, "--manifest", str(manifest)], text=True)
        receipt = json.loads(encoded)
        assert receipt["ok"] and receipt["data"]["verified_frames"] == 1, encoded
        batch = Path(receipt["artifacts"]["batch_directory"])
        png, = batch.glob("frames/*/still/*/frame.png")
        with Image.open(png) as im:
            assert im.size == (128, 128) and min(ImageStat.Stat(im.convert("RGB")).stddev) > 1
        profile = json.loads(next(batch.glob("attempt-*/frame-*/identity.json")).read_text())["profile"]
        assert profile == dict(name="cycles_cpu_still", saved_engine="BLENDER_EEVEE", effective_engine="CYCLES",
                               device="CPU", samples=3, denoising=False), profile
        assert hashlib.sha256(Path(shot["project"]).read_bytes()).hexdigest() == shot["expected_sha256"]
        print("PASS: native EEVEE input -> protected CPU Cycles PNG, source unchanged")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blender", type=Path)
    parser.add_argument("--shared-cli", type=Path)
    args = parser.parse_args()
    check(args.blender.resolve(), args.shared_cli)
