"""Isolated helper for verified local PNG → H.264 review. No Blender process."""
from pathlib import Path
import json
import os
import sys
sys.path.insert(0, "/runtime/tools")
from render_batch_media import encode_sequence, preflight_tools

req = json.loads(sys.argv[1])
available = sorted(os.sched_getaffinity(0))
os.sched_setaffinity(0, set(available[:req["threads"]]))
tools = {"ffmpeg": "/app/ffmpeg", "ffprobe": "/app/ffprobe"}
preflight_tools(**tools, directory="/work")
if req["mode"] == "encode":
    ordered = [Path("/input") / f"{i:06d}.png" for i in range(req["count"])]
    rec = encode_sequence(ordered, "/work/review.mp4", width=req["size"][0],
                          height=req["size"][1], fps=24, **tools)
elif req["mode"] == "probe":
    rec = {"preflight": True}
else:
    raise ValueError("Unknown media operation")
Path("/work/media.json").write_text(json.dumps(rec), encoding="utf-8")
