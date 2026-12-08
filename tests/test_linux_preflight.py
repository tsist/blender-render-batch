"""Linux snapshot faults tested without submitting or rendering."""
import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "runtime/tools/blenderctl"))
from render_batch import copy_verified
from render_batch_linux import guarded_snapshot
from protocol import Failure


@unittest.skipUnless(sys.platform == "linux", "Linux snapshot")
class LinuxPreflight(unittest.TestCase):
    def test_existing_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, target = (Path(tmp) / name for name in ("source", "target"))
            source.write_bytes(b"source")
            digest = hashlib.sha256(b"source").hexdigest()
            original_link = os.link

            def racing_link(a, b):
                target.write_bytes(b"other writer")
                original_link(a, b)

            with patch("render_batch.os.link", side_effect=racing_link):
                with self.assertRaises(FileExistsError):
                    copy_verified(source, target, digest, reader=guarded_snapshot)
            self.assertEqual(target.read_bytes(), b"other writer")
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ["source", "target"])

    def test_replaced_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.write_bytes(b"source")
            with self.assertRaises(Failure):
                with guarded_snapshot(source) as guard:
                    self.assertEqual(b"".join(guard.chunks()), b"source")
                    source.rename(source.with_name("older"))
                    source.write_bytes(b"source")

    def test_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source"
            source.write_bytes(b"source")
            link = Path(tmp) / "link"
            link.symlink_to(source)
            with self.assertRaises(OSError):
                with guarded_snapshot(link):
                    pass


if __name__ == "__main__":
    unittest.main()
