# Raspberry Pi CLI Rework Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the recorder into a Pi appliance: a single `cli.py` (run/setup/uninstall/calibrate/mic), all config in an editable `settings.json` via a new `settings.py`, auto-calibration on missing threshold, persisted mic choice, and systemd install handled by `setup`.

**Architecture:** Three flat scripts, no packaging. `settings.py` (new, pyaudio-free) owns defaults, load/save, paths, and pure resolution logic. `cli.py` (new, stdlib + settings only at top level, engine imported lazily) owns argument parsing, unit rendering, and command orchestration. `auto_record.py` keeps the recording engine but sources every tunable from `settings.py` and resolves the stored mic name-first. Coordination with the web UI stays file-based (`data/record`), untouched.

**Tech Stack:** Python 3.9-compatible (stdlib only: `argparse`, `unittest`, `subprocess`, `json`, `logging`), PyAudio, systemd.

**Spec:** `docs/superpowers/specs/2026-11-28-pi-rework-design.md` — the plan argues from it; executors read both.

## Global Constraints

- Python 3.9 syntax: `typing.Optional/Union/List/Tuple`, no `X | Y`, no `match`.
- Stdlib only — no new runtime dependencies; `requirements.txt` unchanged. Tests use stdlib `unittest`.
- `settings.json` keys (verbatim from spec): `rate` 8000, `channels` 2, `block_size` 500, `silence_stop_seconds` 10, `silence_write_seconds` 2, `listen_buffer_seconds` 1, `default_noise_threshold` 0.1, `noise_threshold` null, `input_device` null. Plus internal state key `first_run` (bool, default true, written by `setup`/first load, consumed by the first `run`).
- Threshold formula: `max(5 * baseline, 0.1)`; baseline measured over ~2 s of audio.
- Unit pins: `ExecStart=<sys.executable> cli.py run`, `User=<invoking user>`, `WorkingDirectory=<script dir>`, `After=sound.target`, `Restart=always`, `RestartSec=1`, installed to `/etc/systemd/system/auto_record.service`; legacy `/lib/systemd/system/auto_record.service` removed when present; `sudo` only on privileged steps.
- `data/record` semantics: bare `run` never touches it; the first-ever start creates it (via `first_run`); `--enabled` creates, `--disabled` removes; the web UI's file toggle keeps working unchanged.
- Trigger/stop rules unchanged: recording starts on 2-of-3 noisy blocks, stops after 10 s of silence, at most 2 s trailing silence written, 1 s listening buffer; recordings < 2 s are discarded.
- `web_server.py`: only its import of `DATA_DIR`/`RECORD_ENABLED_FILE` changes. `auto_record_server.service`, `wav2csv.py`, `record.py`, `play.py` are untouched.
- No venv/PyAudio assumed on the dev machine: pure-logic tests must pass without PyAudio; hardware-dependent tests use `unittest.skipUnless` and are verified manually on the Pi.
- Tests run from the repo root: `python3 -m unittest discover -s tests -t . -v`. Compile check: `python3 -m py_compile settings.py cli.py auto_record.py web_server.py wav2csv.py record.py play.py`.
- Git identity is currently unset on this machine — commit steps fail until the user configures `user.name`/`user.email`.

## Review Focus

Five spec-implied failure modes no task's happy path covers; each pinned to its owning task.

1. **Corrupt/hand-edited `settings.json`** (bad JSON after a Pi power loss or manual edit) — a reasonable person expects the recorder to still start, on defaults, with a warning, not crash. Test in Task 1: `load_settings` on a garbage file returns defaults and logs.
2. **Stored mic absent** (USB mic unplugged; stale index may even name a different device) — expect name-first resolution, then index, then system default; the recorder starts either way. Test in Task 1: `resolve_input_device` with name-missing/index-present, both-missing, and name-matches-at-different-index cases.
3. **Invalid `noise_threshold`** (hand-edited to `0`, `-1`, `"loud"`) — expect it treated as unset so the next start auto-recalibrates, not never/always triggering. Test in Task 1 (`normalize_threshold`), integration pinned in Task 6.
4. **Crash mid-save** (power loss while persisting a calibration) — expect the old `settings.json` intact, never a half-written file. Test in Task 1: `save_settings` writes temp + `os.replace`; injected `os.replace` failure leaves the original untouched.
5. **Re-running `setup`** (or upgrading a Pi installed per the old README) — expect idempotence: existing hand-edited `settings.json` preserved, legacy `/lib` unit stopped and removed, no duplicate units. Tests in Task 5.

---

### Task 1: `settings.py` — defaults, atomic load/save, migration, device resolution

**Files:**
- Create: `settings.py`
- Create: `tests/__init__.py` (empty)
- Create: `tests/test_settings.py`

**Interfaces:**
- Produces (consumed by every later task):
  - `BASE_DIR: str`, `DATA_DIR: str` (`BASE_DIR/data`), `SETTINGS_FILE: str` (`BASE_DIR/settings.json`), `RECORD_ENABLED_FILE: str = "record"`, `LEGACY_CALIBRATION_FILE: str = "calibrated"`
  - `DEFAULTS: dict` — the nine spec keys with their values, plus `"first_run": True`
  - `load_settings(settings_file: str = SETTINGS_FILE) -> dict` — missing file → copy of `DEFAULTS`; invalid JSON → warning log + copy of `DEFAULTS`; else `merge_defaults(stored)`, then `normalize_threshold`, then legacy adoption
  - `merge_defaults(stored: dict) -> dict` — pure; `DEFAULTS` overlaid with `stored` (unknown keys dropped)
  - `normalize_threshold(value: Any) -> Optional[float]` — positive float → float; else `None`
  - `save_settings(config: dict, settings_file: str = SETTINGS_FILE) -> None` — atomic: write `settings_file + ".tmp"`, then `os.replace`
  - `legacy_threshold(data_dir: str = DATA_DIR) -> Optional[float]` — parse `data/calibrated`; positive float or `None`
  - `resolve_input_device(devices: List[dict], stored: Optional[dict]) -> Optional[int]` — pure; `stored=None` → `None` (system default); name match first; no name match and stored index in range → index; else `None`
  - `auto_threshold(baseline: float, floor: float) -> float` — `max(5 * baseline, floor)`
- All functions take optional path parameters (defaulting to the module constants) so tests use temp directories without monkeypatching.

- [ ] **Step 1: Write failing tests** in `tests/test_settings.py`

```python
class TestLoadSettings(unittest.TestCase):
    def test_missing_file_returns_defaults(self): ...
    def test_corrupt_file_returns_defaults_and_warns(self):
        # write "not json{" to tmp settings file; assertLogs("settings") captures a warning
    def test_valid_file_overrides_defaults(self): ...
    def test_merge_drops_unknown_keys(self): ...
    def test_normalize_threshold(self):
        assert normalize_threshold(0) is None
        assert normalize_threshold(-0.5) is None
        assert normalize_threshold("loud") is None
        assert normalize_threshold(0.07) == 0.07
    def test_legacy_calibrated_adopted_when_threshold_missing(self): ...
    def test_legacy_ignored_when_threshold_present(self): ...

class TestSaveSettings(unittest.TestCase):
    def test_roundtrip(self): ...
    def test_save_is_atomic(self):
        # patch os.replace to raise; assert original file bytes unchanged and no ".tmp" left behind

class TestResolveInputDevice(unittest.TestCase):
    DEVICES = [{"index": 0, "name": "Default"}, {"index": 1, "name": "USB Mic"}]
    def test_no_stored_returns_none(self): ...
    def test_name_match_wins_even_at_other_index(self): ...
    def test_name_missing_falls_back_to_index(self): ...
    def test_name_and_index_both_stale_returns_none(self): ...

class TestAutoThreshold(unittest.TestCase):
    def test_quiet_room_hits_floor(self):
        assert auto_threshold(0.001, 0.1) == 0.1
    def test_loud_room_scales(self):
        assert auto_threshold(0.05, 0.1) == 0.25
```

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'settings'`

- [ ] **Step 3: Implement `settings.py`** — stdlib only (`json`, `os`, `logging`, `typing`), no PyAudio import. `load_settings` order: read → `merge_defaults` → normalize `noise_threshold` → if still `None`, `legacy_threshold()` adoption. Log via `logging.getLogger("settings")` (no handlers configured here; callers own logging config).

- [ ] **Step 4: Run tests, verify pass**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS (all)

- [ ] **Step 5: Commit**

```bash
git add settings.py tests/
git commit -m "feat: add settings module with editable JSON config"
```

### Task 2: `cli.py` foundation — argparse, unit template, pure command logic

**Files:**
- Create: `cli.py`
- Create: `tests/test_cli.py`

**Interfaces:**
- Consumes: `settings.py` (Task 1).
- Produces:
  - `UNIT_NAME = "auto_record"`, `UNIT_FILENAME = "auto_record.service"`, `UNIT_INSTALL_DIR = "/etc/systemd/system"`, `LEGACY_UNIT_PATH = "/lib/systemd/system/auto_record.service"`
  - `parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace` — subcommands `run` (`--debug`, mutually exclusive `--enabled`/`--disabled`), `setup`, `uninstall`, `calibrate`, `mic`
  - `build_unit_text(executable: str, user: str, working_dir: str) -> str`
  - `record_state_action(enabled_flag: Optional[bool], first_run: bool, record_file_exists: bool) -> Tuple[str, bool]` — returns `(action, consume)` with `action ∈ {"create", "remove", "none"}`
  - `mic_warning(device_count: int) -> Optional[str]`
  - `check_pyaudio() -> Optional[str]` — uses `importlib.import_module("pyaudio")`; `None` = OK, else the apt/pip instruction text
  - `privileged_install_steps(unit_tmp_path: str, legacy_unit_exists: bool, as_root: bool) -> List[str]` — ordered shell commands; `sudo` prefix unless `as_root`
  - `privileged_uninstall_steps(etc_unit_exists: bool, legacy_unit_exists: bool, as_root: bool) -> List[str]`
  - `main(argv: Optional[List[str]] = None) -> int` — dispatches; `run`/`calibrate`/`mic`/`setup`/`uninstall` are stubs printing "not implemented" and returning 1 in this task
- Top-level imports: stdlib + `settings` only. The engine is imported lazily inside command functions so `cli.py` (and its tests) work without PyAudio.

- [ ] **Step 1: Write failing tests** in `tests/test_cli.py`

```python
class TestParseArgs(unittest.TestCase):
    def test_run_default(self): ...        # no flags
    def test_run_flags(self): ...          # --debug, --enabled, --disabled
    def test_run_rejects_enabled_and_disabled(self): ...
    def test_subcommands_present(self): ...

class TestBuildUnitText(unittest.TestCase):
    def test_pins(self):
        text = build_unit_text("/home/pi/venv/bin/python3", "pi", "/home/pi/smon")
        for pin in ("ExecStart=/home/pi/venv/bin/python3 cli.py run",
                    "User=pi", "WorkingDirectory=/home/pi/smon",
                    "After=sound.target", "Restart=always", "RestartSec=1"):
            assert pin in text

class TestRecordStateAction(unittest.TestCase):
    def test_bare_run_never_touches_existing_state(self):
        assert record_state_action(None, False, False) == ("none", False)
        assert record_state_action(None, False, True) == ("none", False)
    def test_first_run_comes_up_enabled(self):
        assert record_state_action(None, True, False) == ("create", True)
    def test_explicit_flags_override(self):
        assert record_state_action(True, True, False) == ("create", True)
        assert record_state_action(False, True, True) == ("remove", True)

class TestMicWarning(unittest.TestCase):
    def test_no_warning_for_single_device(self): ...
    def test_warning_names_mic_command(self): ...

class TestCheckPyaudio(unittest.TestCase):
    def test_missing_pyaudio_returns_instructions(self):
        # patch importlib.import_module to raise ImportError; result is non-None
        # and mentions portaudio19-dev and pip install -r requirements.txt

class TestInstallSteps(unittest.TestCase):
    def test_steps_install_to_etc_and_enable(self): ...
    def test_legacy_unit_removed_when_present(self): ...
    def test_no_sudo_when_root(self): ...
```

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'cli'`

- [ ] **Step 3: Implement `cli.py`** — argparse with the subcommands above; command functions as stubs. Unit template (exact copy the spec fixes):

```ini
[Unit]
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
```

`privileged_install_steps` order: stop the unit (it may be a running legacy install), remove legacy `/lib` unit if it exists, copy the rendered unit to `/etc/systemd/system/`, `daemon-reload`, `enable --now`.

- [ ] **Step 4: Run tests, verify pass**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add cli.py tests/test_cli.py
git commit -m "feat: add CLI foundation with unit template and state logic"
```

### Task 3: Engine refactor — `auto_record.py` sources config from `settings.py`

**Files:**
- Modify: `auto_record.py` (constant block, `start_session`, `run`, `calibrate`, logging config, module docstring)
- Modify: `web_server.py` (imports only: `auto_record.DATA_DIR`/`RECORD_ENABLED_FILE` → `settings.DATA_DIR`/`settings.RECORD_ENABLED_FILE`)
- Create: `tests/test_engine.py` (guarded with `unittest.skipUnless` on PyAudio importability)

**Interfaces:**
- Consumes: `settings.load_settings`, `settings.resolve_input_device`, `settings.DATA_DIR`, `settings.BASE_DIR`, `settings.RECORD_ENABLED_FILE`, `settings.normalize_threshold`.
- Produces (consumed by Tasks 4–7):
  - `AutoRecordSession(config: Optional[dict] = None)` — `None` → `settings.load_settings()`
  - `start_session(self) -> None` — no `enabled` parameter; never creates/removes `data/record` (state handling moved to `cli.py run`); opens the stream via `resolve_input_device`; keeps the `DATA_DIR` mkdir
  - `run(self) -> None` — unchanged loop, `enabled` parameter removed
  - `calibrate(self) -> None` — existing interactive flow; saves the threshold by fresh `load_settings()` → set `noise_threshold` → `save_settings` (no write to `data/calibrated`)
  - `configure_logging(debug: bool) -> None` — the existing `LOGGING_CONFIG`, log file at `os.path.join(settings.BASE_DIR, "auto_record_log.txt")`
  - Module-level `pyaudio` import and `AudioDataBlock` unchanged (`wav2csv.py` depends on `AudioDataBlock`)
- Engine silence constants become instance fields computed from config: `silence_trigger = silence_stop_seconds * rate / block_size`, etc.

- [ ] **Step 1: Write failing tests** in `tests/test_engine.py`

```python
try:
    import pyaudio  # noqa: F401
    HAVE_PYAUDIO = True
except ImportError:
    HAVE_PYAUDIO = False

@unittest.skipUnless(HAVE_PYAUDIO, "PyAudio not installed")
class TestAudioDataBlock(unittest.TestCase):
    # unchanged-behavior pin: zeros are silent, loud block is noisy
    def test_volume_and_is_noisy(self): ...
```

- [ ] **Step 2: Run tests, verify behavior**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS with the engine test reported `skipped` (no PyAudio on the dev machine) — it runs on the Pi.

- [ ] **Step 3: Refactor `auto_record.py`** — remove the module constant block (`DATA_DIR`, `RECORD_ENABLED_FILE`, `CALIBRATION_FILE`, `RATE`, `BLOCK_SIZE`, `CHANNELS`, the three `SILENCE_*` durations, `DEFAULT_NOISE_THRESHOLD`); keep `FORMAT = pyaudio.paInt16` (internal, not a user setting). Instance fields come from `self.config`; `start_session` builds the device list from PyAudio, logs the chosen device, and passes `input_device_index=<resolved or omitted>` to `audio.open`. Remove the `if __name__ == "__main__"` block (the CLI replaces it). Fix the module docstring to the real behavior: 2-of-3 noisy blocks trigger, 10 s silence stops, at most 2 s trailing silence written, 1 s listening buffer.

- [ ] **Step 4: Apply the minimal `web_server.py` edit** — replace `auto_record.DATA_DIR`/`auto_record.RECORD_ENABLED_FILE` usages with `settings.*` (import `settings` instead of `auto_record`). Nothing else changes.

- [ ] **Step 5: Compile-check everything**

Run: `python3 -m py_compile settings.py cli.py auto_record.py web_server.py wav2csv.py record.py play.py`
Expected: no output, exit 0

- [ ] **Step 6: Run full test suite**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS

- [ ] **Step 7: Commit**

```bash
git add auto_record.py web_server.py tests/test_engine.py
git commit -m "refactor: engine reads config from settings module"
```

### Task 4: `run` command — state handling, debug plumbing, engine start

**Files:**
- Modify: `cli.py` (replace the `run` stub)
- Modify: `tests/test_cli.py` (state application test)

**Interfaces:**
- Consumes: `record_state_action` (Task 2), `settings` (Task 1), `AutoRecordSession.run`, `configure_logging` (Task 3).
- Produces: `cmd_run(args: argparse.Namespace) -> int` — the systemd entry point.

- [ ] **Step 1: Write failing test** in `tests/test_cli.py`

```python
class TestApplyRecordState(unittest.TestCase):
    def test_apply_creates_and_removes_marker_file(self):
        # with a temp dir standing in for settings.DATA_DIR:
        # action "create" -> file exists; "remove" -> file gone; "none" -> untouched
```

- [ ] **Step 2: Run tests, verify the new test fails**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL — no `apply_record_state` yet

- [ ] **Step 3: Implement `cmd_run`** — `apply_record_state(data_dir: str, action: str) -> None` (create/remove/none of `data/record`), then: load settings → compute `(action, consume)` → apply → if `consume`, set `first_run=False` and `save_settings` → `configure_logging(args.debug)` → lazy `import auto_record` → `AutoRecordSession(config).run()`.

- [ ] **Step 4: Run tests, verify pass; compile-check**

Run: `python3 -m unittest discover -s tests -t . -v && python3 -m py_compile cli.py`
Expected: PASS; compile clean

- [ ] **Step 5: Commit**

```bash
git add cli.py tests/test_cli.py
git commit -m "feat: run command with preserved web toggle state"
```

### Task 5: `setup` and `uninstall` commands

**Files:**
- Modify: `cli.py` (replace both stubs)
- Modify: `tests/test_cli.py`

**Interfaces:**
- Consumes: `check_pyaudio`, `build_unit_text`, `privileged_install_steps`, `privileged_uninstall_steps` (Task 2), `settings` (Task 1).
- Produces: `cmd_setup(args) -> int`, `cmd_uninstall(args) -> int`.

- [ ] **Step 1: Write failing tests** in `tests/test_cli.py`

```python
class TestSetup(unittest.TestCase):
    def test_aborts_without_pyaudio_and_writes_nothing(self):
        # patch cli.check_pyaudio to return instructions;
        # cmd_setup returns 1; no settings.json, no unit tmp file created
    def test_creates_settings_only_when_missing(self):
        # pre-existing settings.json content survives cmd_setup's file step
    def test_writes_rendered_unit_to_tmp(self):
        # tmp unit file content pins sys.executable of the running interpreter,
        # getpass.getuser(), settings.BASE_DIR

class TestUninstall(unittest.TestCase):
    def test_steps_only_remove_what_exists(self): ...
```

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL

- [ ] **Step 3: Implement `cmd_setup`** — in order: `check_pyaudio()` → abort with instructions (exit 1) if it fails; ensure `settings.json` exists (create from `load_settings()` only when missing — preserves hand edits); render the unit with `sys.executable`, `getpass.getuser()`, `settings.BASE_DIR` and write to a temp file in `BASE_DIR`; run `privileged_install_steps` via `subprocess.run(..., check=True)` with `as_root = os.geteuid() == 0` (any failure prints the failing step and exits non-zero); delete the temp unit file; list input devices (PyAudio, already verified) and print `mic_warning(...)` when more than one exists; print a summary naming the service, the settings file, and the active device.
  Implement `cmd_uninstall` — run `privileged_uninstall_steps` (stop/disable tolerate a non-running or missing unit; files removed only when they exist; `daemon-reload` last), leaving `data/` and `settings.json` untouched.

- [ ] **Step 4: Run tests, verify pass**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add cli.py tests/test_cli.py
git commit -m "feat: setup and uninstall commands for systemd install"
```

### Task 6: Auto-calibration at start + `calibrate` command

**Files:**
- Modify: `auto_record.py` (baseline measurement, auto-calibration hook in `run`)
- Modify: `cli.py` (replace the `calibrate` stub)
- Modify: `tests/test_cli.py`

**Interfaces:**
- Consumes: `settings.auto_threshold`, `settings.save_settings/load_settings` (Task 1), `AutoRecordSession.calibrate` (Task 3), `UNIT_NAME` (Task 2).
- Produces:
  - `AutoRecordSession.measure_baseline(self, seconds: float = 2.0) -> float` — mean block volume over `seconds`
  - `AutoRecordSession.auto_calibrate(self) -> None` — threshold = `auto_threshold(baseline, config["default_noise_threshold"])`, persist via fresh load-merge-save, log the value
  - `service_active(unit: str = UNIT_NAME) -> bool` in `cli.py` — `systemctl is-active --quiet` (non-systemd machines → `False`)
  - `cmd_calibrate(args) -> int` — stop service if active → `configure_logging(False)` → lazy engine → `AutoRecordSession().calibrate()` → start service if it was active

- [ ] **Step 1: Write failing tests** in `tests/test_cli.py`

```python
class TestServiceControl(unittest.TestCase):
    def test_inactive_when_systemctl_missing(self):
        # patch subprocess.run to raise FileNotFoundError; service_active() is False
    def test_calibrate_stops_and_restarts_only_when_active(self):
        # patch cli.service_active True/False; record the systemctl calls
        # active: stop called before calibration, start after
        # inactive: neither called
```

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL

- [ ] **Step 3: Implement** — `run()` calls `auto_calibrate()` after `start_session()` when `self.noise_threshold is None` (this covers first boot and post-`mic` restarts; `cmd_calibrate`'s interactive path is separate). The interactive `calibrate()` keeps its existing state machine and saves through `settings`.

- [ ] **Step 4: Run tests; verify invalid-threshold integration**

Add to `tests/test_cli.py`: with a temp `settings.json` containing `"noise_threshold": 0`, `load_settings` yields `None` (Task 1's `normalize_threshold`) — assert again here as the Task 6 integration pin.
Run: `python3 -m unittest discover -s tests -t . -v && python3 -m py_compile auto_record.py cli.py`
Expected: PASS; compile clean

- [ ] **Step 5: Commit**

```bash
git add auto_record.py cli.py tests/test_cli.py
git commit -m "feat: auto-calibration on missing threshold, calibrate command"
```

### Task 7: `mic` command

**Files:**
- Modify: `cli.py` (replace the `mic` stub)
- Modify: `tests/test_cli.py`

**Interfaces:**
- Consumes: `settings.resolve_input_device`, `settings.save_settings` (Task 1), `service_active` (Task 6), `check_pyaudio` (Task 2).
- Produces:
  - `format_device_line(info: dict, current_index: Optional[int]) -> str` — e.g. `[*] 1  USB Microphone  channels=2  rate=44100` (`[*]` marks the active pick)
  - `apply_mic_choice(config: dict, info: dict) -> dict` — sets `input_device = {"name": info["name"], "index": info["index"]}` and `noise_threshold = None`; pure
  - `cmd_mic(args) -> int` — guard on `check_pyaudio`; list input devices (max input channels > 0) with the current resolution marked; prompt for an index (`q`/EOF/Ctrl-C aborts with no changes); validate by opening a stream at the configured format (2ch/8kHz/paInt16) and closing it — failure re-prompts; persist via `apply_mic_choice` on a fresh `load_settings()`; print that the threshold resets and auto-calibration runs on next start; restart the service if active.

- [ ] **Step 1: Write failing tests** in `tests/test_cli.py`

```python
class TestMicHelpers(unittest.TestCase):
    def test_format_device_line_marks_current(self): ...
    def test_apply_mic_choice_resets_threshold(self):
        config = {"noise_threshold": 0.07, "input_device": None}
        result = apply_mic_choice(config, {"name": "USB Mic", "index": 1})
        assert result["input_device"] == {"name": "USB Mic", "index": 1}
        assert result["noise_threshold"] is None
```

- [ ] **Step 2: Run tests, verify they fail**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: FAIL

- [ ] **Step 3: Implement `cmd_mic`** as specified above.

- [ ] **Step 4: Run tests, verify pass**

Run: `python3 -m unittest discover -s tests -t . -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add cli.py tests/test_cli.py
git commit -m "feat: mic command with validation and threshold reset"
```

### Task 8: Documentation, cleanup, and full verification

**Files:**
- Modify: `README.md` (commands, setup/uninstall, calibration, mic selection, state files; remove the manual systemd instructions)
- Modify: `AGENTS.md` (commands section and stale gotchas: recorder is `python cli.py ...`, paths are script-relative, `data/calibrated` is migrated-then-ignored)
- Delete: `auto_record.service` (superseded by the unit generated in `setup`; `auto_record_server.service` stays)

**Interfaces:**
- Consumes: everything above — this task changes no code.

- [ ] **Step 1: Rework `README.md`** — replace the manual systemd sections with `python cli.py setup` / `uninstall`; document `run [--debug] [--enabled|--disabled]`, `calibrate`, `mic`, the auto-calibration-on-first-start behavior, `settings.json` and its keys, the `data/` files, and a short "on the Pi" manual checklist: run setup, watch `journalctl -u auto_record` for the auto-calibration threshold line, run `mic` if the wrong device, run `calibrate` for fine-tuning.

- [ ] **Step 2: Update `AGENTS.md`** — Setup and commands section: recorder now `python cli.py [run|setup|uninstall|calibrate|mic]`, tests via `python3 -m unittest discover -s tests -t .`; gotchas: paths are script-relative now, `settings.json` is the config source, `data/calibrated` only read once for migration.

- [ ] **Step 3: Delete the stale unit and verify everything**

Run: `git rm auto_record.service && python3 -m unittest discover -s tests -t . -v && python3 -m py_compile settings.py cli.py auto_record.py web_server.py wav2csv.py record.py play.py`
Expected: removal staged; all tests PASS; compile clean

- [ ] **Step 4: Manual smoke test of the CLI surface (no hardware needed)**

Run: `python3 cli.py --help && python3 cli.py run --help && python3 cli.py setup` (expect the PyAudio-instructions abort, exit 1)
Expected: help text shows all five subcommands; `setup` aborts cleanly with the portaudio/pip instructions

- [ ] **Step 5: Commit**

```bash
git add README.md AGENTS.md
git commit -m "docs: rework README and AGENTS for the CLI rework"
```

- [ ] **Step 6: Pi verification (manual, on the device)** — after the user sets git identity and pushes: `python cli.py setup` → service active; `journalctl -u auto_record` shows device choice + auto-calibration threshold; `python cli.py mic` and `calibrate` restart the service cleanly; `data/` fills with recordings; web UI (manually installed) still lists recordings and toggles; reboot → recorder starts and respects a web-disabled state.
