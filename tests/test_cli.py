"""Tests for cli.py: argument parsing, unit rendering, state logic."""

import contextlib
import io
import os
import tempfile
import unittest
from unittest import mock

import cli
import settings


class TestParseArgs(unittest.TestCase):
    def test_run_default(self):
        args = cli.parse_args(["run"])
        self.assertEqual(args.command, "run")
        self.assertFalse(args.debug)
        self.assertIsNone(args.enabled_flag)

    def test_run_flags(self):
        args = cli.parse_args(["run", "--debug", "--enabled"])
        self.assertTrue(args.debug)
        self.assertTrue(args.enabled_flag)
        args = cli.parse_args(["run", "--disabled"])
        self.assertFalse(args.enabled_flag)

    def test_run_rejects_enabled_and_disabled(self):
        with self.assertRaises(SystemExit):
            cli.parse_args(["run", "--enabled", "--disabled"])

    def test_subcommands_present(self):
        for command in ("run", "setup", "uninstall", "calibrate", "mic"):
            args = cli.parse_args([command])
            self.assertEqual(args.command, command)


class TestBuildUnitText(unittest.TestCase):
    def test_pins(self):
        text = cli.build_unit_text(
            "/home/pi/venv/bin/python3", "pi", "/home/pi/smon")
        for pin in (
            "ExecStart=/home/pi/venv/bin/python3 cli.py run",
            "User=pi",
            "WorkingDirectory=/home/pi/smon",
            "After=sound.target",
            "Restart=always",
            "RestartSec=1",
            "WantedBy=multi-user.target",
        ):
            self.assertIn(pin, text)


class TestRecordStateAction(unittest.TestCase):
    def test_bare_run_never_touches_existing_state(self):
        self.assertEqual(cli.record_state_action(None, False, False),
                         ("none", False))
        self.assertEqual(cli.record_state_action(None, False, True),
                         ("none", False))

    def test_first_run_comes_up_enabled(self):
        self.assertEqual(cli.record_state_action(None, True, False),
                         ("create", True))

    def test_explicit_flags_override(self):
        self.assertEqual(cli.record_state_action(True, True, False),
                         ("create", True))
        self.assertEqual(cli.record_state_action(False, True, True),
                         ("remove", True))


class TestMicWarning(unittest.TestCase):
    def test_no_warning_for_single_device(self):
        self.assertIsNone(cli.mic_warning(1))
        self.assertIsNone(cli.mic_warning(0))

    def test_warning_names_mic_command(self):
        warning = cli.mic_warning(2)
        self.assertIsNotNone(warning)
        self.assertIn("cli.py mic", warning)


class TestCheckPyaudio(unittest.TestCase):
    def test_missing_pyaudio_returns_instructions(self):
        with mock.patch("cli.importlib.import_module",
                        side_effect=ImportError("no module")):
            message = cli.check_pyaudio()
        self.assertIsNotNone(message)
        self.assertIn("portaudio19-dev", message)
        self.assertIn("pip install -r requirements.txt", message)

    def test_present_pyaudio_returns_none(self):
        with mock.patch("cli.importlib.import_module", return_value=object()):
            self.assertIsNone(cli.check_pyaudio())


class TestInstallSteps(unittest.TestCase):
    def test_steps_install_to_etc_and_enable(self):
        steps = cli.privileged_install_steps("/tmp/unit", False, False)
        self.assertTrue(all(step.startswith("sudo ") for step in steps))
        self.assertIn(
            "sudo cp /tmp/unit /etc/systemd/system/auto_record.service", steps)
        self.assertIn("sudo systemctl daemon-reload", steps)
        self.assertIn("sudo systemctl enable --now auto_record", steps)
        self.assertFalse(
            any("/lib/systemd/system" in step for step in steps))

    def test_legacy_unit_removed_when_present(self):
        steps = cli.privileged_install_steps("/tmp/unit", True, False)
        self.assertIn(
            "sudo rm /lib/systemd/system/auto_record.service", steps)

    def test_no_sudo_when_root(self):
        steps = cli.privileged_install_steps("/tmp/unit", True, True)
        self.assertFalse(any(step.startswith("sudo ") for step in steps))

    def test_uninstall_removes_only_existing_units(self):
        steps = cli.privileged_uninstall_steps(True, False, False)
        self.assertIn(
            "sudo rm /etc/systemd/system/auto_record.service", steps)
        self.assertIn("sudo systemctl daemon-reload", steps)
        self.assertFalse(
            any("/lib/systemd/system" in step for step in steps))


class TestApplyRecordState(unittest.TestCase):
    def test_apply_creates_and_removes_marker_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            marker = os.path.join(tmp, settings.RECORD_ENABLED_FILE)
            cli.apply_record_state(tmp, "create")
            self.assertTrue(os.path.isfile(marker))
            cli.apply_record_state(tmp, "none")
            self.assertTrue(os.path.isfile(marker))
            cli.apply_record_state(tmp, "remove")
            self.assertFalse(os.path.isfile(marker))


class TestCmdRun(unittest.TestCase):
    def test_run_aborts_cleanly_without_pyaudio(self):
        args = cli.parse_args(["run"])
        with mock.patch("cli.check_pyaudio", return_value="install pyaudio"):
            with tempfile.TemporaryDirectory() as tmp:
                with mock.patch("cli.settings.DATA_DIR", tmp):
                    with contextlib.redirect_stdout(io.StringIO()):
                        self.assertEqual(cli.cmd_run(args), 1)


if __name__ == "__main__":
    unittest.main()
