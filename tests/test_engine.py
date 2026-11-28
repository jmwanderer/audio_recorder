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


@unittest.skipUnless(HAVE_PYAUDIO, "PyAudio not installed")
class TestMeasureBaseline(unittest.TestCase):
    class FakeStream:
        def __init__(self, value):
            self.value = value

        def read(self, frames):
            # 2 channels, 16-bit: frames * 2 samples * 2 bytes
            count = frames * 2
            return struct.pack("<%dh" % count, *([self.value] * count))

    def make_session(self, value):
        import auto_record
        import settings

        session = auto_record.AutoRecordSession(settings.merge_defaults({}))
        session.in_stream = self.FakeStream(value)
        return session

    def test_silence_baseline_is_zero(self):
        session = self.make_session(0)
        self.assertEqual(session.measure_baseline(0.125), 0.0)
        session.audio.terminate()

    def test_loud_baseline_matches_volume(self):
        session = self.make_session(16000)
        self.assertAlmostEqual(
            session.measure_baseline(0.125), 16000 / 32768.0, places=4)
        session.audio.terminate()


@unittest.skipUnless(HAVE_PYAUDIO, "PyAudio not installed")
class TestShutdownRequest(unittest.TestCase):
    def test_sigterm_handler_sets_flag(self):
        import auto_record
        import settings

        session = auto_record.AutoRecordSession(settings.merge_defaults({}))
        self.assertFalse(session.shutdown_requested)
        session._request_shutdown(None, None)
        self.assertTrue(session.shutdown_requested)
        session.audio.terminate()


if __name__ == "__main__":
    unittest.main()
