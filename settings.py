"""Configuration for the sound-activated audio recorder.

Human-editable settings live in settings.json next to this file. This module
defines the defaults, loads and saves the file atomically, migrates the old
data/calibrated file, and holds the pure helpers shared by the recorder and
the CLI.

Stdlib only and no PyAudio import, so it is safe to import anywhere.
"""

import json
import logging
import os
from typing import Any, List, Optional

logger = logging.getLogger("settings")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
SETTINGS_FILE = os.path.join(BASE_DIR, "settings.json")
RECORD_ENABLED_FILE = "record"
LEGACY_CALIBRATION_FILE = "calibrated"

# The nine user-facing keys from the design, plus internal first-run state.
DEFAULTS = {
    "rate": 8000,
    "channels": 2,
    "block_size": 500,
    "silence_stop_seconds": 10,
    "silence_write_seconds": 2,
    "listen_buffer_seconds": 1,
    "default_noise_threshold": 0.1,
    "noise_threshold": None,
    "input_device": None,
    "first_run": True,
}


def merge_defaults(stored: dict) -> dict:
    """Return DEFAULTS overlaid with the known keys present in stored."""
    result = dict(DEFAULTS)
    for key in DEFAULTS:
        if key in stored:
            result[key] = stored[key]
    return result


def normalize_threshold(value: Any) -> Optional[float]:
    """Return a positive float threshold, or None when unusable."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 0:
        return number
    return None


def _positive_int(value: Any, default: int, key: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = 0
    if number <= 0:
        logger.warning("Invalid %s (%r); using %r", key, value, default)
        return default
    return number


def _positive_float(value: Any, default: float, key: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = 0.0
    if number <= 0:
        logger.warning("Invalid %s (%r); using %r", key, value, default)
        return default
    return number


def normalize_config(config: dict) -> dict:
    """Validate the user-editable values, falling back per key to defaults."""
    result = dict(config)
    for key in ("rate", "channels", "block_size"):
        result[key] = _positive_int(result[key], DEFAULTS[key], key)
    for key in ("silence_stop_seconds", "silence_write_seconds",
                "listen_buffer_seconds", "default_noise_threshold"):
        result[key] = _positive_float(result[key], DEFAULTS[key], key)
    device = result["input_device"]
    if device is not None:
        valid = (
            isinstance(device, dict)
            and isinstance(device.get("name"), str)
            and bool(device.get("name"))
            and isinstance(device.get("index"), int)
        )
        if not valid:
            logger.warning(
                "Invalid input_device (%r); using the system default", device)
            result["input_device"] = None
    return result


def legacy_threshold(data_dir: str = DATA_DIR) -> Optional[float]:
    """Read the pre-rework data/calibrated value, if it holds a positive float."""
    path = os.path.join(data_dir, LEGACY_CALIBRATION_FILE)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r") as file:
            return normalize_threshold(file.read().strip())
    except OSError:
        return None


def load_settings(settings_file: str = SETTINGS_FILE,
                  data_dir: str = DATA_DIR) -> dict:
    """Load settings, falling back to defaults for missing or corrupt files.

    A corrupt file logs a warning and yields the defaults. When no usable
    threshold is stored, an old data/calibrated value is adopted.
    """
    stored = {}
    if os.path.isfile(settings_file):
        try:
            with open(settings_file, "r") as file:
                stored = json.load(file)
            if not isinstance(stored, dict):
                raise ValueError("settings file is not a JSON object")
        except (OSError, ValueError) as error:
            logger.warning(
                "Could not read %s (%s); using defaults", settings_file, error)
            stored = {}

    config = normalize_config(merge_defaults(stored))
    config["noise_threshold"] = normalize_threshold(config["noise_threshold"])
    if config["noise_threshold"] is None:
        legacy = legacy_threshold(data_dir)
        if legacy is not None:
            config["noise_threshold"] = legacy
            # Persist the adopted value before consuming the source so a
            # crash cannot lose it, then retire data/calibrated for good.
            try:
                save_settings(config, settings_file=settings_file)
            except OSError as error:
                logger.warning(
                    "Could not persist migrated calibration (%s)", error)
            else:
                _consume_legacy_calibration(data_dir)
    return config


def _consume_legacy_calibration(data_dir: str) -> None:
    """Rename the adopted legacy calibration file so it is never read again."""
    source = os.path.join(data_dir, LEGACY_CALIBRATION_FILE)
    target = source + ".migrated"
    try:
        os.replace(source, target)
    except OSError as error:
        logger.warning("Could not mark %s as migrated (%s)", source, error)


def save_settings(config: dict, settings_file: str = SETTINGS_FILE) -> None:
    """Write settings atomically and durably: temp file, fsync, os.replace."""
    tmp = settings_file + ".tmp"
    with open(tmp, "w") as file:
        json.dump(config, file, indent=2)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    try:
        os.replace(tmp, settings_file)
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    # Make the rename durable too (best effort; some filesystems refuse).
    try:
        dir_fd = os.open(
            os.path.dirname(os.path.abspath(settings_file)), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def resolve_input_device(devices: List[dict],
                         stored: Optional[dict]) -> Optional[int]:
    """Resolve the stored mic choice to a device index.

    Name first (indices shift across reboots), then the stored index when it
    still exists, else None meaning the system default.
    """
    if not stored:
        return None
    name = stored.get("name")
    if name:
        for device in devices:
            if device.get("name") == name:
                return device["index"]
    index = stored.get("index")
    for device in devices:
        if device.get("index") == index:
            return index
    return None


def auto_threshold(baseline: float, floor: float) -> float:
    """Threshold for baseline-only calibration: 5x the room, never below floor."""
    return max(5.0 * baseline, floor)
