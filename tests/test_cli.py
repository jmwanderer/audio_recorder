"""Tests for cli.py: argument parsing, unit rendering, state logic."""

import contextlib
import getpass
import io
import json
import os
import sys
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


class TestSetup(unittest.TestCase):
    def test_aborts_without_pyaudio_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = os.path.join(tmp, "settings.json")
            unit_path = os.path.join(tmp, cli.UNIT_FILENAME + ".tmp")
            with mock.patch("cli.check_pyaudio", return_value="install"), \
                 mock.patch("cli.settings.SETTINGS_FILE", settings_path), \
                 mock.patch("cli.settings.BASE_DIR", tmp):
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    self.assertEqual(
                        cli.cmd_setup(cli.parse_args(["setup"])), 1)
                self.assertIn("install", output.getvalue())
            self.assertFalse(os.path.exists(settings_path))
            self.assertFalse(os.path.exists(unit_path))

    def test_creates_settings_only_when_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                file.write('{"rate": 16000}')
            with mock.patch("cli.settings.SETTINGS_FILE", path):
                self.assertFalse(cli.ensure_settings_json())
            with open(path) as file:
                self.assertEqual(file.read(), '{"rate": 16000}')

            missing = os.path.join(tmp, "fresh.json")
            with mock.patch("cli.settings.SETTINGS_FILE", missing), \
                 mock.patch("cli.settings.DATA_DIR", tmp):
                self.assertTrue(cli.ensure_settings_json())
            with open(missing) as file:
                self.assertEqual(json.load(file)["rate"], 8000)

    def test_writes_rendered_unit_to_tmp(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch("cli.settings.BASE_DIR", tmp):
                path = cli.write_unit_file()
                self.assertEqual(
                    path, os.path.join(tmp, "auto_record.service.tmp"))
                with open(path) as file:
                    text = file.read()
        self.assertIn("ExecStart=%s cli.py run" % sys.executable, text)
        self.assertIn("User=%s" % getpass.getuser(), text)
        self.assertIn("WorkingDirectory=%s" % tmp, text)


class TestUninstall(unittest.TestCase):
    def test_runs_uninstall_steps(self):
        with mock.patch("cli.os.path.exists", return_value=False):
            with mock.patch("cli.run_steps", return_value=None) as run_steps:
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(
                        cli.cmd_uninstall(cli.parse_args(["uninstall"])), 0)
        self.assertTrue(run_steps.called)


class TestServiceControl(unittest.TestCase):
    def test_inactive_when_systemctl_missing(self):
        with mock.patch("cli.subprocess.run", side_effect=FileNotFoundError):
            self.assertFalse(cli.service_active())

    def test_calibrate_stops_and_restarts_only_when_active(self):
        order = []

        def record_steps(steps):
            for step in steps:
                order.append("stop" if "systemctl stop" in step else "start")
            return None

        def record_calibration():
            order.append("calibrate")

        args = cli.parse_args(["calibrate"])
        with mock.patch("cli.service_active", return_value=True), \
             mock.patch("cli.run_steps", side_effect=record_steps), \
             mock.patch("cli.run_interactive_calibration",
                        side_effect=record_calibration), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_calibrate(args), 0)
        self.assertEqual(order, ["stop", "calibrate", "start"])

        order.clear()
        with mock.patch("cli.service_active", return_value=False), \
             mock.patch("cli.run_steps", side_effect=record_steps), \
             mock.patch("cli.run_interactive_calibration",
                        side_effect=record_calibration), \
             contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.cmd_calibrate(args), 0)
        self.assertEqual(order, ["calibrate"])


    def test_calibrate_aborts_when_stop_fails(self):
        order = []
        with mock.patch("cli.service_active", return_value=True), \
             mock.patch("cli.stop_service",
                        return_value="systemctl stop auto_record"), \
             mock.patch("cli.run_interactive_calibration",
                        side_effect=lambda: order.append("calibrate")), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(
                cli.cmd_calibrate(cli.parse_args(["calibrate"])), 1)
        self.assertEqual(order, [])
        self.assertIn("stop", output.getvalue())

    def test_calibrate_reports_restart_failure(self):
        with mock.patch("cli.service_active", return_value=True), \
             mock.patch("cli.stop_service", return_value=None), \
             mock.patch("cli.start_service",
                        return_value="systemctl start auto_record"), \
             mock.patch("cli.run_interactive_calibration"), \
             contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertEqual(
                cli.cmd_calibrate(cli.parse_args(["calibrate"])), 1)
        self.assertIn("restarted", output.getvalue())


class TestInvalidThresholdIntegration(unittest.TestCase):
    def test_zero_threshold_loads_as_unset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as file:
                json.dump({"noise_threshold": 0}, file)
            config = settings.load_settings(settings_file=path, data_dir=tmp)
        self.assertIsNone(config["noise_threshold"])


class TestMicHelpers(unittest.TestCase):
    INFO = {"index": 1, "name": "USB Mic", "maxInputChannels": 2,
            "defaultSampleRate": 44100}

    def test_format_device_line_marks_current(self):
        line = cli.format_device_line(self.INFO, 1)
        self.assertIn("[*]", line)
        self.assertIn("USB Mic", line)
        self.assertIn("channels=2", line)
        other = cli.format_device_line(self.INFO, None)
        self.assertNotIn("[*]", other)

    def test_apply_mic_choice_resets_threshold(self):
        config = {"noise_threshold": 0.07, "input_device": None}
        result = cli.apply_mic_choice(config, {"name": "USB Mic", "index": 1})
        self.assertEqual(
            result["input_device"], {"name": "USB Mic", "index": 1})
        self.assertIsNone(result["noise_threshold"])


if __name__ == "__main__":
    unittest.main()
