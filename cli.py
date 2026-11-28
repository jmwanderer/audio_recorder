"""Command line interface for the sound-activated audio recorder.

Subcommands: run, setup, uninstall, calibrate, mic.

Imports stdlib plus settings only; the recorder engine is imported lazily
inside command functions so the CLI works without PyAudio.
"""

import argparse
import getpass
import importlib
import os
import subprocess
import sys
from typing import List, Optional, Tuple

import settings

UNIT_NAME = "auto_record"
UNIT_FILENAME = "auto_record.service"
UNIT_INSTALL_DIR = "/etc/systemd/system"
LEGACY_UNIT_PATH = "/lib/systemd/system/auto_record.service"

UNIT_TEMPLATE = """[Unit]
Description=Audio Recorder Service
After=sound.target

[Service]
Type=simple
Restart=always
RestartSec=1
User={user}
WorkingDirectory={working_dir}
ExecStart={executable} cli.py run

[Install]
WantedBy=multi-user.target
"""


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse the command line into a namespace with a command attribute."""
    parser = argparse.ArgumentParser(
        prog="cli.py", description="Sound-activated audio recorder")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="start the recorder engine (what systemd launches)")
    run_parser.add_argument(
        "--debug", action="store_true", help="log debug output to stdout")
    state = run_parser.add_mutually_exclusive_group()
    state.add_argument(
        "--enabled", dest="enabled_flag", action="store_true", default=None,
        help="force recording on")
    state.add_argument(
        "--disabled", dest="enabled_flag", action="store_false", default=None,
        help="force recording off")

    subparsers.add_parser(
        "setup", help="install and enable the systemd service")
    subparsers.add_parser(
        "uninstall", help="remove the systemd service")
    subparsers.add_parser(
        "calibrate", help="run interactive calibration")
    subparsers.add_parser(
        "mic", help="choose the input device")
    return parser.parse_args(argv)


def build_unit_text(executable: str, user: str, working_dir: str) -> str:
    """Render the systemd unit with the detected interpreter, user, and paths."""
    return UNIT_TEMPLATE.format(
        executable=executable, user=user, working_dir=working_dir)


def record_state_action(enabled_flag: Optional[bool], first_run: bool,
                        record_file_exists: bool) -> Tuple[str, bool]:
    """Decide how `run` treats data/record; returns (action, consume_first_run).

    Bare runs never touch an existing state file; only the first-ever start
    creates it. Explicit flags always win.
    """
    if enabled_flag is True:
        return ("create", True)
    if enabled_flag is False:
        return ("remove", True)
    if first_run:
        return ("create", True)
    return ("none", False)


def mic_warning(device_count: int) -> Optional[str]:
    """Warn after setup when several inputs exist, naming the mic command."""
    if device_count <= 1:
        return None
    return (
        "Multiple input devices found (%d). If the recorder picks the wrong "
        "microphone, choose one with: python3 cli.py mic" % device_count)


def check_pyaudio() -> Optional[str]:
    """Return None when PyAudio imports, else installation instructions."""
    try:
        importlib.import_module("pyaudio")
    except ImportError:
        return (
            "PyAudio is not available, so the recorder cannot run.\n"
            "Install the system PortAudio package first:\n"
            "  Raspberry Pi OS: sudo apt install portaudio19-dev\n"
            "  macOS:           brew install portaudio\n"
            "Then install the Python dependencies:\n"
            "  pip install -r requirements.txt")
    return None


def _elevate(command: str, as_root: bool) -> str:
    return command if as_root else "sudo " + command


def privileged_install_steps(unit_tmp_path: str, legacy_unit_exists: bool,
                             as_root: bool) -> List[str]:
    """Ordered shell commands that install and enable the recorder service."""
    commands = [
        "systemctl stop %s || true" % UNIT_NAME,
    ]
    if legacy_unit_exists:
        commands.append("rm %s" % LEGACY_UNIT_PATH)
    commands.extend([
        "cp %s %s/%s" % (unit_tmp_path, UNIT_INSTALL_DIR, UNIT_FILENAME),
        "systemctl daemon-reload",
        "systemctl enable --now %s" % UNIT_NAME,
    ])
    return [_elevate(command, as_root) for command in commands]


def privileged_uninstall_steps(etc_unit_exists: bool, legacy_unit_exists: bool,
                               as_root: bool) -> List[str]:
    """Ordered shell commands that stop and remove the recorder service."""
    commands = [
        "systemctl stop %s || true" % UNIT_NAME,
        "systemctl disable %s || true" % UNIT_NAME,
    ]
    if etc_unit_exists:
        commands.append("rm %s/%s" % (UNIT_INSTALL_DIR, UNIT_FILENAME))
    if legacy_unit_exists:
        commands.append("rm %s" % LEGACY_UNIT_PATH)
    commands.append("systemctl daemon-reload")
    return [_elevate(command, as_root) for command in commands]


def apply_record_state(data_dir: str, action: str) -> None:
    """Create, remove, or leave the data/record enable marker."""
    path = os.path.join(data_dir, settings.RECORD_ENABLED_FILE)
    if action == "create":
        os.makedirs(data_dir, exist_ok=True)
        with open(path, "w"):
            pass
    elif action == "remove":
        try:
            os.remove(path)
        except FileNotFoundError:
            pass


def cmd_run(args: argparse.Namespace) -> int:
    """Start the recorder engine, preserving the web toggle state."""
    message = check_pyaudio()
    if message is not None:
        print(message)
        return 1

    config = settings.load_settings()
    record_file = os.path.join(settings.DATA_DIR, settings.RECORD_ENABLED_FILE)
    action, consume = record_state_action(
        args.enabled_flag,
        bool(config.get("first_run")),
        os.path.isfile(record_file),
    )
    apply_record_state(settings.DATA_DIR, action)
    if consume:
        config["first_run"] = False
        settings.save_settings(config)

    # Lazy import: the engine needs PyAudio, the rest of the CLI does not.
    import auto_record
    auto_record.configure_logging(args.debug)
    session = auto_record.AutoRecordSession(config)
    session.run()
    return 0


def ensure_settings_json() -> bool:
    """Create settings.json from defaults when missing; True if created."""
    if os.path.isfile(settings.SETTINGS_FILE):
        return False
    config = settings.load_settings(
        settings_file=settings.SETTINGS_FILE, data_dir=settings.DATA_DIR)
    settings.save_settings(config, settings_file=settings.SETTINGS_FILE)
    return True


def write_unit_file() -> str:
    """Render the unit for this interpreter, user and path; return temp path."""
    text = build_unit_text(sys.executable, getpass.getuser(), settings.BASE_DIR)
    path = os.path.join(settings.BASE_DIR, UNIT_FILENAME + ".tmp")
    with open(path, "w") as file:
        file.write(text)
    return path


def run_steps(steps: List[str]) -> Optional[str]:
    """Run shell commands in order; return the first failing step or None."""
    for step in steps:
        result = subprocess.run(step, shell=True)
        if result.returncode != 0:
            return step
    return None


def count_input_devices() -> int:
    """Count input-capable devices; PyAudio must already be importable."""
    pyaudio = importlib.import_module("pyaudio")
    audio = pyaudio.PyAudio()
    try:
        return sum(
            1 for i in range(audio.get_device_count())
            if audio.get_device_info_by_index(i)["maxInputChannels"] > 0)
    finally:
        audio.terminate()


def cmd_setup(args: argparse.Namespace) -> int:
    """Install settings and the systemd service, then start it."""
    message = check_pyaudio()
    if message is not None:
        print(message)
        return 1

    if ensure_settings_json():
        print("Created %s with defaults" % settings.SETTINGS_FILE)
    else:
        print("Keeping existing %s" % settings.SETTINGS_FILE)

    unit_path = write_unit_file()
    try:
        steps = privileged_install_steps(
            unit_path,
            os.path.exists(LEGACY_UNIT_PATH),
            os.geteuid() == 0,
        )
        failed = run_steps(steps)
    finally:
        try:
            os.remove(unit_path)
        except OSError:
            pass
    if failed is not None:
        print("Setup failed at: %s" % failed)
        return 1

    config = settings.load_settings(
        settings_file=settings.SETTINGS_FILE, data_dir=settings.DATA_DIR)
    device = config.get("input_device")
    device_name = device.get("name") if isinstance(device, dict) else None
    print("Service %s installed and started." % UNIT_NAME)
    print("Settings file: %s" % settings.SETTINGS_FILE)
    print("Input device: %s" % (device_name or "system default"))

    warning = mic_warning(count_input_devices())
    if warning is not None:
        print(warning)
    return 0


def cmd_uninstall(args: argparse.Namespace) -> int:
    """Stop and remove the service, leaving data/ and settings.json."""
    steps = privileged_uninstall_steps(
        os.path.exists(os.path.join(UNIT_INSTALL_DIR, UNIT_FILENAME)),
        os.path.exists(LEGACY_UNIT_PATH),
        os.geteuid() == 0,
    )
    failed = run_steps(steps)
    if failed is not None:
        print("Uninstall failed at: %s" % failed)
        return 1
    print("Removed the %s service; data/ and settings.json were kept."
          % UNIT_NAME)
    return 0


def service_active(unit: str = UNIT_NAME) -> bool:
    """Return True when systemd reports the unit as active."""
    try:
        result = subprocess.run(["systemctl", "is-active", "--quiet", unit])
    except FileNotFoundError:
        return False
    return result.returncode == 0


def stop_service() -> Optional[str]:
    """Stop the recorder service; returns the failing step, if any."""
    return run_steps([_elevate("systemctl stop %s" % UNIT_NAME,
                               os.geteuid() == 0)])


def start_service() -> Optional[str]:
    """Start the recorder service; returns the failing step, if any."""
    return run_steps([_elevate("systemctl start %s" % UNIT_NAME,
                               os.geteuid() == 0)])


def run_interactive_calibration() -> None:
    """Run the engine's interactive calibration (needs PyAudio)."""
    import auto_record
    auto_record.configure_logging(False)
    auto_record.AutoRecordSession().calibrate()


def cmd_calibrate(args: argparse.Namespace) -> int:
    """Run interactive calibration with the service paused around it."""
    was_active = service_active()
    if was_active:
        failed = stop_service()
        if failed is not None:
            print("Could not stop the service at: %s" % failed)
            return 1
    restart_failed = None
    try:
        run_interactive_calibration()
    finally:
        if was_active:
            restart_failed = start_service()
    if restart_failed is not None:
        print("Calibration finished, but the service could not be "
              "restarted at: %s" % restart_failed)
        return 1
    return 0


def format_device_line(info: dict, current_index: Optional[int]) -> str:
    """One listing line; [*] marks the currently selected input."""
    marker = "[*]" if info.get("index") == current_index else "   "
    return "%s %d  %s  channels=%d  rate=%d" % (
        marker,
        info["index"],
        info["name"],
        int(info.get("maxInputChannels", 0)),
        int(info.get("defaultSampleRate", 0)),
    )


def apply_mic_choice(config: dict, info: dict) -> dict:
    """Persist a mic pick and invalidate the threshold from the old mic."""
    config["input_device"] = {"name": info["name"], "index": info["index"]}
    config["noise_threshold"] = None
    return config


def validate_device(audio, info: dict, config: dict) -> bool:
    """Open and close a test stream at the configured format."""
    pyaudio = importlib.import_module("pyaudio")
    try:
        stream = audio.open(
            format=pyaudio.paInt16,
            channels=int(config["channels"]),
            rate=int(config["rate"]),
            input=True,
            frames_per_buffer=int(config["block_size"]),
            input_device_index=info["index"],
        )
        stream.close()
        return True
    except (OSError, ValueError):
        return False


def cmd_mic(args: argparse.Namespace) -> int:
    """List input devices, validate the pick, persist it, restart service."""
    message = check_pyaudio()
    if message is not None:
        print(message)
        return 1

    pyaudio = importlib.import_module("pyaudio")
    audio = pyaudio.PyAudio()
    try:
        config = settings.load_settings(
            settings_file=settings.SETTINGS_FILE, data_dir=settings.DATA_DIR)
        devices = [
            audio.get_device_info_by_index(i)
            for i in range(audio.get_device_count())
            if audio.get_device_info_by_index(i)["maxInputChannels"] > 0
        ]
        current = settings.resolve_input_device(
            [{"index": d["index"], "name": d["name"]} for d in devices],
            config["input_device"])

        print("Input devices:")
        for device in devices:
            print(format_device_line(device, current))
        print("Current: %s" % (
            "system default" if current is None else str(current)))

        while True:
            try:
                answer = input("Device index to use (q to quit): ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nAborted; no changes.")
                return 1
            if answer.lower() == "q":
                print("Aborted; no changes.")
                return 1
            try:
                index = int(answer)
            except ValueError:
                print("Enter a device index or q.")
                continue
            chosen = next((d for d in devices if d["index"] == index), None)
            if chosen is None:
                print("No input device with that index.")
                continue
            if not validate_device(audio, chosen, config):
                print("Could not open that device; choose another.")
                continue
            config = apply_mic_choice(config, chosen)
            settings.save_settings(
                config, settings_file=settings.SETTINGS_FILE)
            print(
                "Saved %s. The noise threshold resets and auto-calibration "
                "runs on the next start." % chosen["name"])
            break
    finally:
        audio.terminate()

    if service_active():
        print("Restarting the %s service..." % UNIT_NAME)
        failed = stop_service()
        if failed is None:
            failed = start_service()
        if failed is not None:
            print("Saved the device, but restarting the service failed at: %s"
                  % failed)
            return 1
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    """Dispatch to the requested subcommand."""
    args = parse_args(argv)
    handlers = {
        "run": cmd_run,
        "setup": cmd_setup,
        "uninstall": cmd_uninstall,
        "calibrate": cmd_calibrate,
        "mic": cmd_mic,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
