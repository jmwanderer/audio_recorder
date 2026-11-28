"""Guarded tests for the recorder engine (require PyAudio)."""

import struct
import unittest

try:
    import pyaudio  # noqa: F401
    HAVE_PYAUDIO = True
except ImportError:
    HAVE_PYAUDIO = False


@unittest.skipUnless(HAVE_PYAUDIO, "PyAudio not installed")
class TestAudioDataBlock(unittest.TestCase):
    def test_volume_and_is_noisy(self):
        """Zeros are silent; full-scale loud blocks are noisy."""
        import auto_record

        silence = struct.pack("<100h", *([0] * 100))
        loud = struct.pack("<100h", *([16000] * 100))

        quiet_block = auto_record.AudioDataBlock(silence)
        loud_block = auto_record.AudioDataBlock(loud)

        self.assertEqual(quiet_block.volume, 0.0)
        self.assertFalse(quiet_block.is_noisy(0.1))
        self.assertAlmostEqual(
            loud_block.volume, 16000 / 32768.0, places=4)
        self.assertTrue(loud_block.is_noisy(0.1))


if __name__ == "__main__":
    unittest.main()
