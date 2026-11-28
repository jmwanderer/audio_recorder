"""Tests for settings.py: defaults, load/save, migration, device resolution."""

import json
import os
import tempfile
import unittest
from unittest import mock

import settings


SPEC_DEFAULTS = {
    "rate": 8000,
    "channels": 2,
    "block_size": 500,
    "silence_stop_seconds": 10,
    "silence_write_seconds": 2,
    "listen_buffer_seconds": 1,
    "default_noise_threshold": 0.1,
}


class TestLoadSettings(unittest.TestCase):
    def test_missing_file_returns_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = settings.load_settings(
                settings_file=os.path.join(tmp, "settings.json"),
                data_dir=tmp,
            )
        for key, value in SPEC_DEFAULTS.items():
            self.assertEqual(result[key], value)
        self.assertIsNone(result["noise_threshold"])
        self.assertIsNone(result["input_device"])
        self.assertTrue(result["first_run"])

    def test_corrupt_file_returns_defaults_and_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                file.write("not json{")
            with self.assertLogs("settings", level="WARNING"):
                result = settings.load_settings(
                    settings_file=path, data_dir=tmp)
        self.assertEqual(result["rate"], 8000)

    def test_valid_file_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                json.dump(
                    {"rate": 16000, "noise_threshold": 0.2, "first_run": False},
                    file,
                )
            result = settings.load_settings(
                settings_file=path, data_dir=tmp)
        self.assertEqual(result["rate"], 16000)
        self.assertEqual(result["noise_threshold"], 0.2)
        self.assertFalse(result["first_run"])

    def test_merge_drops_unknown_keys(self):
        merged = settings.merge_defaults({"rate": 44100, "bogus": 1})
        self.assertEqual(merged["rate"], 44100)
        self.assertNotIn("bogus", merged)
        self.assertEqual(set(merged), set(settings.DEFAULTS))

    def test_normalize_threshold(self):
        self.assertIsNone(settings.normalize_threshold(0))
        self.assertIsNone(settings.normalize_threshold(-0.5))
        self.assertIsNone(settings.normalize_threshold("loud"))
        self.assertIsNone(settings.normalize_threshold(None))
        self.assertEqual(settings.normalize_threshold(0.07), 0.07)

    def test_legacy_calibrated_adopted_when_threshold_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(
                os.path.join(tmp, settings.LEGACY_CALIBRATION_FILE), "w"
            ) as file:
                file.write("0.071")
            result = settings.load_settings(
                settings_file=os.path.join(tmp, "settings.json"),
                data_dir=tmp,
            )
        self.assertEqual(result["noise_threshold"], 0.071)

    def test_invalid_scalar_types_fall_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                json.dump({
                    "rate": "8kHz",
                    "channels": -2,
                    "block_size": 0,
                    "default_noise_threshold": "loud",
                }, file)
            with self.assertLogs("settings", level="WARNING"):
                config = settings.load_settings(
                    settings_file=path, data_dir=tmp)
        self.assertEqual(config["rate"], 8000)
        self.assertEqual(config["channels"], 2)
        self.assertEqual(config["block_size"], 500)
        self.assertEqual(config["default_noise_threshold"], 0.1)

    def test_invalid_input_device_falls_back_to_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                json.dump({"input_device": "USB Mic"}, file)
            with self.assertLogs("settings", level="WARNING"):
                config = settings.load_settings(
                    settings_file=path, data_dir=tmp)
        self.assertIsNone(config["input_device"])

    def test_legacy_adopted_once_then_consumed(self):
        with tempfile.TemporaryDirectory() as tmp:
            legacy = os.path.join(tmp, settings.LEGACY_CALIBRATION_FILE)
            with open(legacy, "w") as file:
                file.write("0.071")
            path = os.path.join(tmp, "settings.json")
            result = settings.load_settings(settings_file=path, data_dir=tmp)
            self.assertEqual(result["noise_threshold"], 0.071)
            # The adopted value is persisted immediately.
            with open(path) as file:
                self.assertEqual(json.load(file)["noise_threshold"], 0.071)
            # The legacy source is consumed, never consulted again.
            self.assertFalse(os.path.exists(legacy))
            # Simulate a mic change: threshold reset to null.
            with open(path, "w") as file:
                json.dump({"noise_threshold": None}, file)
            result = settings.load_settings(settings_file=path, data_dir=tmp)
            self.assertIsNone(result["noise_threshold"])

    def test_legacy_ignored_when_threshold_present(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(
                os.path.join(tmp, settings.LEGACY_CALIBRATION_FILE), "w"
            ) as file:
                file.write("0.071")
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                json.dump({"noise_threshold": 0.2}, file)
            result = settings.load_settings(
                settings_file=path, data_dir=tmp)
        self.assertEqual(result["noise_threshold"], 0.2)


class TestSaveSettings(unittest.TestCase):
    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            config = settings.merge_defaults({})
            config["noise_threshold"] = 0.07
            settings.save_settings(config, settings_file=path)
            with open(path) as file:
                stored = json.load(file)
        self.assertEqual(stored["noise_threshold"], 0.07)

    def test_save_fsyncs_file_and_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            config = settings.merge_defaults({})
            with mock.patch("settings.os.fsync") as fsync:
                settings.save_settings(config, settings_file=path)
        self.assertGreaterEqual(fsync.call_count, 2)

    def test_save_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                file.write("original")
            config = settings.merge_defaults({})
            with mock.patch("settings.os.replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    settings.save_settings(config, settings_file=path)
            with open(path) as file:
                self.assertEqual(file.read(), "original")
            self.assertFalse(os.path.exists(path + ".tmp"))


class TestResolveInputDevice(unittest.TestCase):
    DEVICES = [
        {"index": 0, "name": "Default"},
        {"index": 1, "name": "USB Mic"},
    ]

    def test_no_stored_returns_none(self):
        self.assertIsNone(settings.resolve_input_device(self.DEVICES, None))

    def test_name_match_wins_even_at_other_index(self):
        stored = {"name": "USB Mic", "index": 9}
        self.assertEqual(settings.resolve_input_device(self.DEVICES, stored), 1)

    def test_name_missing_falls_back_to_index(self):
        stored = {"name": "Gone Mic", "index": 0}
        self.assertEqual(settings.resolve_input_device(self.DEVICES, stored), 0)

    def test_name_and_index_both_stale_returns_none(self):
        stored = {"name": "Gone Mic", "index": 9}
        self.assertIsNone(settings.resolve_input_device(self.DEVICES, stored))


class TestAutoThreshold(unittest.TestCase):
    def test_quiet_room_hits_floor(self):
        self.assertEqual(settings.auto_threshold(0.001, 0.1), 0.1)

    def test_loud_room_scales(self):
        self.assertEqual(settings.auto_threshold(0.05, 0.1), 0.25)


if __name__ == "__main__":
    unittest.main()
