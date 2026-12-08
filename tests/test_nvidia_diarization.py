import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from speaker_diarization import detect_speaker_turns, read_turns, checked_file

class NvidiaTests(unittest.TestCase):
    def test_missing_model_never_starts_native_process(self):
        with tempfile.TemporaryDirectory() as root, patch("speaker_diarization.subprocess.run") as launch:
            with self.assertRaisesRegex(RuntimeError, "missing"):
                detect_speaker_turns(bytes(16),Path(root))
            launch.assert_not_called()

    def test_bad_checksum(self):
        with tempfile.TemporaryDirectory() as root:
            model=Path(root)/"model"
            model.write_bytes(b"bad")
            with self.assertRaisesRegex(RuntimeError,"checksum mismatch"):
                checked_file(model,"00"*32)

    def test_overlap_is_neutral(self):
        a="SPEAKER f 1 0 2 <NA> <NA> speaker_1 <NA> <NA>"
        b="SPEAKER f 1 1 2 <NA> <NA> speaker_2 <NA> <NA>"
        self.assertEqual(read_turns(a+"\n"+b,3),((0.0,"speaker_1"),(1.0,None),(2.0,"speaker_2"),(3.0,None)))

    def test_invalid_output(self):
        for x in ("nan","-1","99"):
            with self.assertRaises(RuntimeError):
                read_turns(f"SPEAKER f 1 {x} 1 <NA> <NA> speaker_1 <NA> <NA>",3)

    def test_silence(self):
        self.assertEqual(read_turns("",3),())
