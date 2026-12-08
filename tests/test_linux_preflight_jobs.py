"""Exercise the Linux job lifecycle with real OS processes and a non-rendering stub."""
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "runtime/tools/blenderctl"))


@unittest.skipUnless(sys.platform == "linux", "Linux process and filesystem contracts")
class PreflightJobs(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.bin = self.base / "fake-blender"
        self.bin.write_text("#!" + sys.executable + """
import json, os, sys, time
from pathlib import Path
request = Path(sys.argv[-1])
assert "--offline-mode" in sys.argv and "--disable-autoexec" in sys.argv and "-f" not in sys.argv
(request.parent / "probe.pid").write_text(str(os.getpid()))
while Path(__file__).with_name("pause").exists():
    time.sleep(.02)
request.with_name("source-settings.json").write_text(json.dumps({"build":"simulated","cache_manifest":None}))
""")
        self.bin.chmod(0o700)
        self.src = self.base / "fixture.blend"
        self.src.write_bytes(b"synthetic")
        self.manifest = self.base / "manifest.json"
        self.manifest.write_text(json.dumps({
            "version": "1.0", "backend": "local", "min_free_mb": 0,
            "delivery":{"width":1920,"height":1080,"fps":[24,1],"color":"SDR","review_codec":"h264"},
            "shots":[{"id":"s1","project":str(self.src),"expected_sha256":hashlib.sha256(b"synthetic").hexdigest(),
                      "scene":"Scene","view_layer":"ViewLayer","camera":"Camera","frame_start":1,"frame_end":2,
                      "settings":"source","device":{"backend":"CPU"}}]}))
        self.job = self.base / "jobs/preflight/job"
        self.pause = self.base / "pause"
        self.first = ("preflight","--job-id","job","--manifest",str(self.manifest))

    def command(self, *args):
        return [sys.executable, str(ROOT/"batch_cli.py"), "--jobs-dir", str(self.base/"jobs"),
                "--blender", str(self.bin), "render","batch", *args]

    def run_cli(self, *args):
        proc = subprocess.run(self.command(*args), capture_output=True, text=True, timeout=10)
        return json.loads(proc.stdout)

    def start_waiting(self):
        self.pause.touch()
        proc = subprocess.Popen(self.command(*self.first), stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(lambda: (proc.kill(), proc.communicate()) if proc.poll() is None else None)
        until = time.monotonic() + 10
        while time.monotonic() < until:
            if proc.poll() is not None:
                self.fail(proc.communicate())
            markers = list(self.job.glob("attempt-*/s-s1/probe.pid"))
            if markers and markers[0].read_text():
                return proc, int(markers[0].read_text())
            time.sleep(.03)
        self.fail("probe did not reach fixture gate")

    def test_two_writers_status_cancel_and_resume(self):
        proc, pid = self.start_waiting()
        self.assertEqual(self.run_cli("preflight-status","job")["data"]["state"],"checking")
        for args in (self.first, ("preflight-resume", "job")):
            self.assertEqual(self.run_cli(*args)["error"]["code"], "CONFLICT")
        self.assertTrue(self.run_cli("preflight-cancel", "job")["data"]["cancellation_requested"])
        out, _ = proc.communicate(timeout=5)
        self.assertEqual(json.loads(out)["error"]["code"], "CANCELLED")
        self.assertFalse(Path(f"/proc/{pid}").exists())
        self.assertEqual(self.run_cli("preflight-status","job")["data"]["state"],"cancelled")
        self.assertFalse((self.job / "preflight.json").exists())
        # Only a new attempt can publish; a changed source must still fail SHA-256.
        self.src.write_bytes(b"changed")
        self.assertEqual(self.run_cli("preflight-resume","job")["error"]["code"],"CONFLICT")
        self.assertFalse((self.job / "preflight.json").exists())
        self.src.write_bytes(b"synthetic")
        self.pause.unlink()
        done = self.run_cli("preflight-resume","job")["data"]
        self.assertFalse(done["render_started"])
        self.assertEqual(done["state"], "inputs_verified")
        self.assertEqual(done["shots"][0]["blender_build"], "simulated")
        self.assertEqual(self.run_cli("preflight-status","job")["data"], done)
        self.assertEqual(self.run_cli("preflight-resume","job")["error"]["code"],"CONFLICT")
        self.assertEqual(len(list(self.job.glob("attempt-*"))),3)
        self.assertFalse((self.base/"jobs/b").exists())

    def test_supervisor_lost_during_probe(self):
        proc, pid = self.start_waiting()
        proc.kill()
        proc.communicate(timeout=5)
        # On a non-reaping container init, the dead orphan may be a zombie.
        until = time.monotonic() + 3
        path = Path(f"/proc/{pid}/stat")
        while path.exists() and path.read_text().rsplit(")",1)[1].split()[0] != "Z":
            self.assertLess(time.monotonic(), until, "orphan still running")
            time.sleep(.03)
        self.assertEqual(self.run_cli("preflight-status","job")["data"]["state"],"interrupted")
        self.assertFalse((self.job / "preflight.json").exists())
        self.pause.unlink()
        self.assertEqual(self.run_cli("preflight-resume","job")["data"]["state"],"inputs_verified")

    def test_publication_kill_before_and_after_commit(self):
        # Test-only injected process death at the receipt's atomic link boundary.
        for after in (False, True):
            with self.subTest(after=after):
                path = self.base / str(after)
                path.mkdir()
                script = """import os, signal, sys
from pathlib import Path
import render_batch_preflight_jobs as j
original = os.link
def stop(a,b):
    if sys.argv[2]=='True':original(a,b)
    os.kill(os.getpid(),signal.SIGKILL)
j.os.link = stop
j.publish(Path(sys.argv[1]), {'complete':True})
"""
                case = subprocess.run([sys.executable, "-c", script, str(path), str(after)],
                                      cwd=ROOT/"runtime/tools/blenderctl")
                self.assertEqual(case.returncode, -signal.SIGKILL)
                from render_batch_preflight_jobs import publish
                receipt = path / "preflight.json"
                if after:
                    self.assertEqual(json.loads(receipt.read_text()), {"complete":True})
                    with self.assertRaises(FileExistsError):
                        publish(path, {"replacement":True})
                    self.assertEqual(json.loads(receipt.read_text()), {"complete":True})
                else:
                    self.assertFalse(receipt.exists())
                    publish(path, {"resumed":True})
                    self.assertEqual(json.loads(receipt.read_text()), {"resumed":True})

    def test_linux_cannot_mutate_production_jobs(self):
        for op in ("resume", "cancel"):
            data = self.run_cli(op, "0123456789abcdef")
            self.assertEqual(data["error"]["code"], "UNSUPPORTED")
        self.assertFalse((self.base/"jobs/b").exists())

    def start_at_registration(self, boundary):
        gate = self.base / "registration"
        script = """
import os, signal, sys, time
from pathlib import Path
import render_batch_preflight_jobs as j
original = j.register_directory
boundary, gate = sys.argv[1:3]
def stop(a,b):
    if boundary != 'before':
        original(a,b)
    if boundary == 'hold':
        Path(gate).touch()
        while not Path(gate + '.release').exists():
            time.sleep(.02)
        return
    os.kill(os.getpid(), signal.SIGKILL)
j.register_directory = stop
sys.path.insert(0, str(Path(sys.argv[3]).parent))
import batch_cli
sys.exit(batch_cli.main(sys.argv[4:]))
"""
        args = [sys.executable, "-c", script, boundary, str(gate), *self.command(*self.first)[1:]]
        proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                cwd=ROOT / "runtime/tools/blenderctl")
        self.addCleanup(lambda: (proc.kill(), proc.communicate()) if proc.poll() is None else None)
        return proc, gate

    def test_kill_before_registration_leaves_name_available(self):
        proc, _ = self.start_at_registration("before")
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertEqual(self.run_cli("preflight-status", "job")["error"]["code"], "NOT_FOUND")
        self.assertEqual(self.run_cli(*self.first)["data"]["state"], "inputs_verified")

    def test_kill_after_registration_leaves_request_resumable(self):
        proc, _ = self.start_at_registration("after")
        proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, -signal.SIGKILL)
        self.assertTrue((self.job / "request.json").is_file())
        self.assertFalse((self.job / "state.json").exists())
        self.assertEqual(self.run_cli("preflight-status", "job")["data"]["state"], "interrupted")
        self.assertEqual(self.run_cli("preflight-resume", "job")["data"]["state"], "inputs_verified")

    def test_original_writer_owns_just_registered_job(self):
        proc, gate = self.start_at_registration("hold")
        until = time.monotonic() + 5
        while not gate.exists():
            if proc.poll() is not None:
                self.fail(proc.communicate())
            self.assertLess(time.monotonic(), until, "registration gate not reached")
            time.sleep(.02)
        self.assertEqual(self.run_cli("preflight-status", "job")["data"]["state"], "initializing")
        self.assertEqual(self.run_cli("preflight-resume", "job")["error"]["code"], "CONFLICT")
        self.assertEqual(self.run_cli(*self.first)["error"]["code"], "CONFLICT")
        gate.with_suffix(".release").touch()
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual(json.loads(out)["data"]["state"], "inputs_verified")
        self.assertEqual(len(list(self.job.glob("attempt-*"))), 1)

    def test_registration_does_not_replace_existing_empty_directory(self):
        from render_batch_preflight_jobs import register_directory
        from protocol import Failure
        staged, existing = self.base / "staged", self.base / "existing"
        staged.mkdir()
        existing.mkdir()
        old_inode = existing.stat().st_ino
        with self.assertRaises(Failure) as error:
            register_directory(staged, existing)
        self.assertEqual(error.exception.code, "CONFLICT")
        self.assertEqual(existing.stat().st_ino, old_inode)
        self.assertTrue(staged.is_dir())
