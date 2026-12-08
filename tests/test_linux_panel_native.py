"""Optional native registration/operator test. Set BLENDER_BATCH_TEST_BINARY explicitly.
This test replaces the Blender CLI worker at the owner-selected test launcher; it never renders.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BIN = os.getenv("BLENDER_BATCH_TEST_BINARY")

@unittest.skipUnless(BIN and sys.platform == "linux", "requires explicit native Blender test binary")
class LinuxPanelNative(unittest.TestCase):
    def test_registered_operators_submit_pause_resume(self):
        given = os.getenv("BLENDER_BATCH_TEST_EVIDENCE")
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(given or tmp)
            work.mkdir(parents=True, exist_ok=True)
            fixture = work/"standin"/"blender"
            fixture.parent.mkdir()
            shutil.copyfile(ROOT/"tests/linux_frame_standin.py",fixture)
            fixture.chmod(0o700)
            app = work / "owner-known-package"
            (app/"runtime/tools/blenderctl").mkdir(parents=True)
            shutil.copyfile(ROOT/"runtime/tools/blenderctl/render_batch_probe_exec.py",
                            app/"runtime/tools/blenderctl/render_batch_probe_exec.py")
            launcher = app/"batch_cli.py"
            launcher.write_text("""# test owner-selected launcher; NEVER pass a real blender to submit
import hashlib,json,os,sys
from pathlib import Path
args=sys.argv[1:]
binary=Path(%r)
assert hashlib.sha256(binary.read_bytes()).hexdigest()==%r
assert '--blender' in args
args[args.index('--blender')+1]=str(binary)
with open(%r,'a') as f:f.write(json.dumps(args)+'\\n')
os.execv(sys.executable,[sys.executable,'-I',%r,*args])
""" % (str(fixture),hashlib.sha256(fixture.read_bytes()).hexdigest(),str(work/"dispatch.log"),str(ROOT/"batch_cli.py")))
            jobroot=work/"jobs"
            test_script=work/"verify.py"
            test_script.write_text("""import bpy,sys,time,json,hashlib
from pathlib import Path
root=Path(%r); out=Path(%r)
sys.path.insert(0,str(root/'runtime/tools'))
import render_batch_workflow_addon as add
from render_batch_workflow_addon import ui
add.register()
assert ui.RBW_PT_batch_status.is_registered and ui.RBW_OT_submit.is_registered
m=bpy.context.window_manager
s=bpy.context.scene
s.render.engine='CYCLES'; s.cycles.device='CPU';s.cycles.use_denoising=False;s.cycles.samples=1
s.render.resolution_x=160;s.render.resolution_y=90;s.frame_start=1;s.frame_end=4
s.render_batch_ui.scope='SEQUENCE'
# Leave the select-and-enable preferences unset first: no external scheduler or render.
assert bpy.ops.rbw.submit_from_scene()=={'CANCELLED'}
assert not (out/'dispatch.log').exists()
m.render_batch_launcher=%r;m.render_batch_linux_python=%r;m.render_batch_jobs_root=%r
m.render_batch_linux_cpu_review=True
original=out/'original.blend';bpy.ops.wm.save_as_mainfile(filepath=str(original))
orig=hashlib.sha256(original.read_bytes()).hexdigest()
assert bpy.ops.rbw.submit_from_scene()=={'FINISHED'}
deadline=time.monotonic()+75
def wait(test):
    while time.monotonic()<deadline:
        v=test()
        if v:return v
        time.sleep(.03)
    raise ValueError('Timed out; '+str([(str(p),p.read_text()[-400:]) for p in (out/'jobs').rglob('result.json')]))
job=wait(lambda: next((out/'jobs').glob('gui-submissions/render-*'),None))
batch=wait(lambda: next((out/'jobs'/'linux-frames').glob('[a-f0-9]'*16),None))
wait(lambda: next(batch.glob('attempt-*/frame-*/heartbeat'), None))
assert bpy.ops.rbw.pause_gui_batch()=={'FINISHED'}
wait(lambda:(job/'result.json').exists())
result=json.loads((job/'result.json').read_text())
assert result['state']=='paused' and result['ok'],result
wait(lambda: ui._RUNNER._tick() is None and not ui._RUNNER.running)
m.render_batch_directory=str(batch)
png=batch/'frames/shot01/preview/000001/frame.png'
before=[hashlib.sha256(png.read_bytes()).hexdigest(),png.stat().st_ino,png.stat().st_mtime_ns]
assert bpy.ops.rbw.resume_batch()=={'FINISHED'}
def completed():
    state=json.loads((batch/'status.json').read_text());return state if state['state']=='completed' else None
done=wait(completed)
wait(lambda: next((out/'jobs').glob('gui-submissions/resume-*/result.json'),None))
wait(lambda: ui._RUNNER._tick() is None and not ui._RUNNER.running)
panel_status=add.read_batch_status(batch)
assert panel_status['shots'][0]['completed_frames']==8 and panel_status['shots'][0]['total_frames']==8
assert panel_status['shots'][0]['final'].endswith('review.mp4')
after=[hashlib.sha256(png.read_bytes()).hexdigest(),png.stat().st_ino,png.stat().st_mtime_ns]
assert before==after and hashlib.sha256(original.read_bytes()).hexdigest()==orig
assert (batch/done['review']).is_file() and done['verified_frames']==8
evidence={'version':bpy.app.version_string,'build':bpy.app.build_hash.decode(),'native_raster':False,
 'test_worker':'explicit no-bpy standin','registered':True,'ops':['submit_from_scene','pause_gui_batch','resume_batch'],
 'gated_default':True,'first_frame_before':before,'first_frame_after':after,'source_sha':orig,
 'prepared':str(job/'render-ready.blend'),'status':done,'batch':str(batch)}
add.unregister()
assert not ui.RBW_OT_submit.is_registered
add.register();assert ui.RBW_OT_submit.is_registered;add.unregister()
evidence['unregister_reregister']=True
(out/'panel-receipt.json').write_text(json.dumps(evidence,indent=2))
""" % (str(ROOT),str(work),str(launcher),sys.executable,str(jobroot)))
            env={**os.environ,"HOME":str(work),"XDG_CACHE_HOME":str(work/"cache"),
                 "XDG_CONFIG_HOME":str(work/"config"),"BLENDER_USER_RESOURCES":str(work/"blender-profile")}
            cmd=[str(Path(BIN).resolve()),"-b","--factory-startup","--offline-mode","--disable-autoexec","--threads",
                 "1","--python-exit-code","74","--python",str(test_script)]
            with (work/"native.log").open("wb") as f:
                done=subprocess.run(cmd,stdin=subprocess.DEVNULL,stdout=f,stderr=f,env=env,timeout=100)
            self.assertEqual(done.returncode,0,(work/"native.log").read_text()[-5000:])
            receipt=json.loads((work/"panel-receipt.json").read_text())
            self.assertFalse(receipt["native_raster"])
            dispatched=[json.loads(x) for x in (work/"dispatch.log").read_text().splitlines()]
            self.assertEqual([next(x[i+1] for i,k in enumerate(x) if k=="batch") for x in dispatched],
                             ["submit","cancel","resume"])
            self.assertIn("--linux-cpu-review",dispatched[0])
            self.assertNotIn("--async",dispatched[0])
