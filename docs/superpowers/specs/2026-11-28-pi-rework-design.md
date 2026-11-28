# Design: Raspberry Pi Rework of the Sound-Activated Recorder

Date: 2026-11-28
Status: Approved by project owner, 2026-11-28

## Intent and why

The project runs on a Raspberry Pi as an appliance. Today it is a handful of
scripts with hardcoded constants, manual systemd installation steps (unit files
hardcoding `User=pi` and `/home/pi/smon`), interactive-only calibration, and a
default-device microphone choice that is known to pick the wrong device under
systemd. The rework makes it installable and operable as an appliance:

- a CLI `setup` command configures the program to start on device boot
- calibration runs automatically when no calibration is stored, and remains
  invokable as a command
- the microphone can be chosen via a command
- all configuration settings move out of `auto_record.py` into a separate,
  human-editable settings file

## Goals

- A single new CLI, `cli.py` (argparse, stdlib, no new dependencies), with
  subcommands: `run`, `setup`, `uninstall`, `calibrate`, `mic`.
- A new `settings.py` module (defaults + load/save) backing a human-editable
  `settings.json`, created with defaults by `setup`; the mic choice and the
  calibration threshold persist there.
- All config constants removed from `auto_record.py` and sourced from
  `settings.py`.
- Mic selection persisted as name + index, resolved name-first (device indices
  shift on the Pi across reboots/hotplug), index second, system default last.
- Auto-calibration at recorder start when no threshold is stored.
- Migration: an existing `data/calibrated` value is adopted into
  `settings.json` on first load; `data/calibrated` is not read afterward.
  The `data/record` enable/disable file toggle is untouched so the web UI
  keeps working.
- Script-relative paths (fixes the documented "must run from repo root" gotcha).
- `web_server.py` receives a minimal compatibility edit only (its imports of
  `DATA_DIR` / `RECORD_ENABLED_FILE` move to `settings.py`); it remains a
  separately, manually installed service. `auto_record_server.service` is
  untouched.
- Docs reworked: README to the new commands, the stale `auto_record.py`
  module docstring (0.25 s trigger / 5 s stop) corrected to the real behavior
  (2-of-3 blocks trigger, 10 s silence stops, <=2 s trailing silence written,
  1 s listening buffer), and `AGENTS.md` updated to match.

## Non-goals

- No packaging: the project stays standalone scripts run from a checkout.
- No `serve` web subcommand and no web-service auto-install (owner chose
  recorder-only scope).
- No live, restart-free config pickup in the running recorder.
- No new runtime dependencies.
- No changes to `wav2csv.py`, `record.py`, `play.py`.

## Anti-goals

- Do not break the `data/record` file toggle the web UI uses.
- Do not silently drop recordings on service restart (in-progress recordings
  are closed out and kept if >= 2 s, existing behavior).
- Do not require editing Python code to change a setting.

## Constraints

- Python 3.9-compatible syntax (`typing.Union`/`Optional`, no `X | Y`).
- PyAudio requires system PortAudio; the code must import it.
- systemd on Raspberry Pi OS.
- `web_server.py` imports must keep working.
- The recorder engine's trigger/stop rules are unchanged.

## Approaches

Each decision point below was put to the project owner; options, trade-offs,
and the owner's pick.

1. **Automatic calibration without a person.** Options: (a) baseline-only
   auto-calibration; (b) drop to interactive calibration on first boot;
   (c) fall back to the built-in default threshold. Picked (a): measure
   background noise and set the threshold from it; no human needed, and the
   interactive `calibrate` command remains for fine-tuning.
2. **Settings file form.** Options: (a) human-editable JSON loaded at runtime;
   (b) a Python `settings.py` constants module. Picked (a): values can be
   tuned on the Pi without touching code.
3. **CLI scope.** Options: (a) one CLI managing the recorder only;
   (b) one CLI managing both recorder and web server. Picked (a): the web
   server stays a separate, manually installed script/unit; the CLI gets only
   the minimal `web_server.py` compatibility edit.
4. **Applying mic/calibration changes.** Options: (a) restart the service
   around the change; (b) live pickup by the running engine. Picked (a):
   simple and robust; it also removes the documented pain of calibrating a
   running service.
5. **Restart vs. the web toggle.** Options: (a) preserve the disabled state
   across restarts; (b) keep today's behavior where every start re-enables
   recording. Picked (a): the appliance remembers "off" across reboots and
   mic/calibrate restarts; the very first start after setup still comes up
   enabled.
6. **Setup interactivity.** Options: (a) non-interactive setup that warns when
   multiple input devices are detected; (b) interactive mic picker during
   setup. Picked (a): setup installs and starts immediately; the warning
   prints the exact `mic` command to run.

## The how, as decided

### CLI commands

| Command | Behavior |
|---|---|
| `run [--debug] [--enabled\|--disabled]` | The engine systemd launches. Bare `run` never touches `data/record` — the web UI's state stands. The first-ever start (a `first_run` marker consumed from `settings.json`) comes up enabled. `--enabled`/`--disabled` are explicit overrides. `--debug` keeps today's stdout/DEBUG logging. |
| `setup` | Verifies PyAudio imports in the invoking (venv) interpreter; on failure prints the apt/pip instructions and aborts — never runs apt itself. Writes `settings.json` with defaults as the invoking user, adopting any old `data/calibrated` value. Generates the systemd unit: `ExecStart=<venv python> cli.py run`, detected user, script directory as `WorkingDirectory`, `After=sound.target`, `Restart=always`. Removes a legacy `/lib/systemd/system/auto_record.service` if present, installs to `/etc/systemd/system`, enables and starts. Only the privileged steps (unit copy, systemctl) run under `sudo`; checks and file writes do not. Ends by warning when more than one input device is detected, printing the exact `mic` command. |
| `uninstall` | Stops, disables, removes the `/etc` unit (and a legacy `/lib` unit if present), runs `daemon-reload`. Leaves `data/` and `settings.json` in place. Replaces the README's manual removal instructions. |
| `calibrate` | If the service is running: stops it. Runs the existing interactive calibration flow through the chosen mic, saves the threshold to `settings.json`, then restarts the service if it was running. |
| `mic` | Lists input devices (index, name, max input channels, default sample rate, current selection marked), prompts for a pick, validates the device opens a stream at the configured format (2ch/8kHz/16-bit), persists name + index, resets `noise_threshold` to null, restarts the service if running — the next start auto-recalibrates for the new mic. |

### settings.json (defaults written by `setup`)

```json
{
  "rate": 8000,
  "channels": 2,
  "block_size": 500,
  "silence_stop_seconds": 10,
  "silence_write_seconds": 2,
  "listen_buffer_seconds": 1,
  "default_noise_threshold": 0.1,
  "noise_threshold": null,
  "input_device": null
}
```

### Engine (`auto_record.py`)

- Constants (`DATA_DIR`, `RATE`, `BLOCK_SIZE`, `FORMAT`, `CHANNELS`, silence
  durations, default threshold) move to `settings.py`.
- The input stream opens the stored mic by name first, index second, system
  default last.
- On start with no stored threshold: measure ~2 s of background, set
  `threshold = max(5 * baseline, 0.1)` (the 5x matches the existing
  "louder than 5x baseline" rule; the 0.1 floor keeps a silent room from
  producing hair-trigger recordings), persist and log it.
- Both the auto-calibration at start and interactive `calibrate` resolve the
  device through the same name-first fallback as recording — never calibrate
  on a different mic than the one recording.
- First-run handling per the `run` row above.
- All paths resolve script-relative.

## What is left to the builder

Mechanical details the owner does not need to decide: exact `settings.json`
key names beyond those shown; argparse structure and help text; unit template
contents beyond the pins specified above; the `first_run` marker mechanism;
log handler wiring under `settings.py`; how `settings.py` exposes constants to
`web_server.py`.

## Builder-check resolutions (settled by the designer, owner can veto)

1. Calibration paths open the configured mic, not the system default.
2. `setup` elevation is per-step: checks run in the invoking interpreter;
   only unit copy + systemctl run under `sudo`; the unit's `ExecStart` pins
   `sys.executable`; `settings.json` is written as the invoking user.
3. Changing the mic resets `noise_threshold` (a threshold is measured per
   mic); the next start auto-recalibrates.
4. `run --debug` is kept (parity with today's troubleshooting mode).
5. `setup`/`uninstall` detect and clean a legacy `/lib/systemd/system`
   install so an upgraded-in-place Pi never has two competing units.
