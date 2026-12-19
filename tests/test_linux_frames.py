import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ID = "0123456789abcdef"
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()


@unittest.skipUnless(sys.platform == "linux" and shutil.which("bwrap"), "Linux/bwrap only")
class FrameFlow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p = Path(tmp.name)
        app = self.p / "app"
        app.mkdir()
        blender = app / "blender"
        shutil.copyfile(ROOT / "tests/linux_frame_standin.py", blender)
        blender.chmod(0o700)
        self.source = self.p / "foo.blend"
        self.source.write_bytes(b"synthetic-source-only")
        self.tex = self.p / "assets/t.bin"
        self.tex.parent.mkdir()
        self.tex.write_bytes(b"synthetic dependency")
        shot = {"id":"A", "project":str(self.source), "expected_sha256":sha(self.source),
                "scene":"Scene", "view_layer":"ViewLayer","camera":"Camera","frame_start":1,"frame_end":2,
                "settings":"source","device":{"backend":"CPU"},
                "resources":[{"path":"assets/t.bin","expected_sha256":sha(self.tex)}]}
        spec = {"version":"1.0","backend":"local","min_free_mb":0,"cpu_threads":1,"shots":[shot],
                "delivery":{"width":1920,"height":1080,"fps":[24,1],"color":"SDR","review_codec":"h264"}}
        self.manifest = self.p / "manifest.json"
        self.manifest.write_text(json.dumps(spec))
        self.jobs = self.p / "jobs"
        self.batch = self.jobs / "linux-frames" / ID
        self.cli = [sys.executable, str(ROOT/"batch_cli.py"), "--blender", str(blender),
                    "--jobs-dir", str(self.jobs), "render", "batch"]
        self.submit = ["submit","--linux-frames-only","--linux-job-id",ID,"--manifest",str(self.manifest)]

    def public(self, *args):
        p = subprocess.run([*self.cli,*args], capture_output=True, timeout=25)
        return p.returncode, json.loads(p.stdout)

    def start(self):
        p = subprocess.Popen([*self.cli, *self.submit],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(),p.communicate()) if p.poll() is None else None)
        return p

    def running(self):
        proc = self.start()
        end = time.monotonic()+12
        while time.monotonic()<end:
            self.assertIsNone(proc.poll(), "submit stopped before fixture ran: " +
                              (str(proc.communicate()) if proc.poll() is not None else ""))
            found = list(self.batch.glob("attempt-*/frame-*/heartbeat"))
            if found and found[0].stat().st_size>1: return proc,found[0]
            time.sleep(.015)
        self.fail("No live descendant in the second frame attempt")

    def assert_stopped(self, heartbeat):
        time.sleep(.20)
        stop = heartbeat.stat().st_size
        time.sleep(.26)
        self.assertEqual(stop,heartbeat.stat().st_size)

    def test_cancel_resume_verified_output_only(self):
        p, beat = self.running()
        self.assertEqual(self.public("status",ID)[1]["data"]["state"], "running")
        self.assertEqual(self.public("resume",ID)[1]["error"]["code"], "CONFLICT")
        self.assertEqual(self.public(*self.submit)[1]["error"]["code"], "CONFLICT")
        first = self.batch / "frames/A/preview/000001/frame.png"
        sig = first.stat().st_ino, sha(first), first.stat().st_mtime_ns
        self.assertTrue(self.public("cancel",ID)[1]["data"]["cancellation_requested"])
        p.communicate(timeout=8)
        self.assert_stopped(beat)
        self.assertEqual(self.public("wait",ID,"--wait-seconds","0")[1]["data"]["state"], "paused")
        self.source.unlink()
        self.tex.unlink()
        self.manifest.unlink()
        code, result = self.public("resume",ID)
        self.assertEqual((code,result.get("error")), (0,None))
        self.assertEqual(result["data"]["verified_frames"],4)
        self.assertEqual((first.stat().st_ino,sha(first),first.stat().st_mtime_ns),sig)
        self.assertEqual(len(list(self.batch.glob("frames/*/*/*/receipt.json"))),4)
        self.assertFalse(list(self.batch.rglob("*.mp4")))
        self.assertEqual(self.public("resume",ID)[1]["error"]["code"],"CONFLICT")

    def test_sigkill_and_stale_foreign_target_never_replaced(self):
        p, beat = self.running()
        p.kill()
        p.communicate(timeout=8)
        self.assert_stopped(beat)
        self.assertEqual(self.public("status",ID)[1]["data"]["state"], "interrupted")
        foreign = self.batch / "frames/A/preview/000002"
        foreign.mkdir()
        (foreign/"frame.png").write_bytes(b"unverified foreign output")
        self.assertNotEqual(self.public("resume",ID)[0],0)
        self.assertEqual((foreign/"frame.png").read_bytes(), b"unverified foreign output")
        self.assertEqual(self.public("status",ID)[1]["data"]["state"], "failed")

    def test_corrupted_previously_committed_frame_never_reused(self):
        p, _ = self.running()
        self.public("cancel", ID)
        p.communicate(timeout=8)
        first = self.batch / "frames/A/preview/000001/frame.png"
        first.write_bytes(b"changed")
        self.assertEqual(self.public("resume",ID)[1]["error"]["code"],"CONFLICT")
        self.assertEqual(first.read_bytes(),b"changed")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "real FFmpeg / FFprobe")
    def test_real_encoder_and_ordered_movie_from_synthetic_frames(self):
        args = self.submit.copy()
        args[args.index("--linux-frames-only")] = "--linux-cpu-review"
        args += ["--ffmpeg", str(Path(shutil.which("ffmpeg")).resolve()),
                 "--ffprobe", str(Path(shutil.which("ffprobe")).resolve())]
        code, result = self.public(*args)
        self.assertEqual((code, result.get("error")), (0, None))
        self.assertEqual(result["data"]["verified_frames"], 4)
        ordered = self.batch / result["data"]["review"]
        self.assertTrue(ordered.is_file())
        self.assertEqual(len(list(self.batch.glob("movies/**/review.mp4"))), 3)
        rec = json.loads((ordered.parent/"receipt.json").read_text())
        self.assertEqual(rec["sha256"],sha(ordered))
        self.assertEqual(rec["frame_hashes"], [
            sha(self.batch / f"frames/A/final/{i:06d}/frame.png") for i in (1,2)])
        report = subprocess.check_output([shutil.which("ffprobe"), "-v","error","-show_streams",
                                          "-of","json",str(ordered)])
        movie = json.loads(report)["streams"][0]
        self.assertEqual((movie["codec_name"],movie["width"],movie["height"],movie["nb_frames"],
                          movie["color_transfer"]),("h264",1920,1080,"2","bt709"))

    def test_successful_resume_after_sigkill_and_original_mutation(self):
        p,beat = self.running()
        p.kill()
        p.communicate(timeout=8)
        self.assert_stopped(beat)
        self.source.write_bytes(b"unrelated replacement")
        self.tex.write_bytes(b"changed dependency")
        self.assertEqual(self.public("resume",ID)[1]["data"]["verified_frames"],4)

    def test_public_receipt_metadata_must_identify_resume_work_unit(self):
        p, _ = self.running()
        self.public("cancel", ID)
        p.communicate(timeout=8)
        rc = self.batch / "frames/A/preview/000001/receipt.json"
        png = rc.parent / "frame.png"
        saved = json.loads(rc.read_text())
        stat = (png.stat().st_ino, png.stat().st_mtime_ns, sha(png))
        for field, bad in [("frame", 2),("frame", True),("shot","B"),("stage","final"),
                           ("width",1920),("height",1080)]:
            with self.subTest(field=field,bad=bad):
                rc.write_text(json.dumps({**saved,field:bad}))
                self.assertEqual(self.public("resume",ID)[1]["error"]["code"],"CONFLICT")
                self.assertEqual(json.loads(rc.read_text())[field],bad)
                self.assertEqual((png.stat().st_ino,png.stat().st_mtime_ns,sha(png)),stat)

    def still_request(self):
        m = json.loads(self.manifest.read_text())
        m["delivery"] = dict(width=96, height=64, samples=4, color="SDR", format="PNG")
        m["shots"][0].update(frame_end=1, settings="cycles_cpu_still")
        return m

    def test_explicit_still_publishes_only_requested_size_and_frame(self):
        before = sha(self.source)
        self.manifest.write_text(json.dumps(self.still_request()))
        a = [v if v != "--linux-frames-only" else "--linux-cpu-still" for v in self.submit]
        code, result = self.public(*a)
        self.assertEqual((code, result.get("error")), (0, None))
        self.assertEqual(result["data"]["verified_frames"], 1)
        receipts = list(self.batch.glob("frames/*/*/*/receipt.json"))
        self.assertEqual(len(receipts), 1)
        rec = json.loads(receipts[0].read_text())
        self.assertEqual((rec["stage"], rec["frame"], rec["width"], rec["height"]), ("still", 1, 96, 64))
        self.assertEqual(sha(self.source), before)
        self.assertFalse(list(self.batch.rglob("*.mp4")))

    def test_explicit_still_rejects_batch_contract_or_invalid_limits(self):
        a = [v if v != "--linux-frames-only" else "--linux-cpu-still" for v in self.submit]
        for key, val in (("samples", 257), ("samples", True), ("width", 0), ("height", 2049)):
            m = self.still_request()
            m["delivery"][key] = val
            self.manifest.write_text(json.dumps(m))
            self.assertNotEqual(self.public(*a)[0], 0)
        m = self.still_request()
        m["shots"][0]["frame_end"] = 2
        self.manifest.write_text(json.dumps(m))
        self.assertNotEqual(self.public(*a)[0], 0)
        self.manifest.write_text(json.dumps(self.still_request()))
        self.assertNotEqual(self.public(*self.submit)[0], 0)
        self.assertFalse(self.batch.exists())

    def test_wrong_dependency_hash_no_job_or_frame(self):
        self.tex.write_bytes(b"changed")
        code,d = self.public(*self.submit)
        self.assertNotEqual(code,0)
        self.assertEqual(d["error"]["code"],"CONFLICT")
        self.assertFalse(self.batch.exists())
