#!/usr/bin/python3
"""TEST ONLY. Emit deterministic synthetic PNGs, never import bpy or render."""
import binascii
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
import time
import zlib

q = json.loads(sys.argv[-1])
source = (Path("/input") / q["project"]).read_bytes()
assert not Path(q["shot"]["project"]).exists(), "original project leaked into the namespace"
proof = {"source_sha": hashlib.sha256(source).hexdigest()}
for member in q["members"]:
    p = Path("/input") / member
    try:
        with p.open("ab") as handle:
            handle.write(b"bad")
    except OSError:
        pass
    else:
        raise RuntimeError("Frozen child input was writable")
    proof[member] = hashlib.sha256(p.read_bytes()).hexdigest()
identity = {"build": "synthetic-test-only", "source_settings": proof}
if q["operation"] == "frame":
    assert q["identity"] == identity
    # Heartbeat in the private attempt observes the actual fate of a descendant
    # without looking up or signalling a PID from a previous invocation.
    if q["frame"] == 2 and q["size"][0] == 480:
        subprocess.Popen(["/usr/bin/python3", "-c",
            "import time;f=open('/work/heartbeat','ab',buffering=0);\nwhile True:f.write(b'.');time.sleep(.04)"])
        time.sleep(1.0)
    w, h = q["size"]
    raw = (b"\0" + bytes([q["frame"] % 255, 30, 40]) * w) * h
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", binascii.crc32(name + data))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w,h,8,2,0,0,0)) + chunk(b"IDAT",zlib.compress(raw)) + chunk(b"IEND",b"")
    Path("/work/frame.png").write_bytes(png)
Path("/work/identity.json").write_text(json.dumps(identity))
