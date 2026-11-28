# Sound Activated Audio Recorder

Auto Record records audio into WAV files on a Raspberry Pi. Instead of
recording continuously, it creates separate recordings: recording starts when
noise exceeds a calibrated threshold and stops after a period of silence.

The project is designed to run as an appliance: one command installs it as a
systemd service that starts on boot, calibration happens automatically when no
threshold is stored, and the microphone can be chosen from the command line.

The recordings are accessible through a simple web service implemented in
`web_server.py`, installed separately.

## Scripts

- `cli.py`: The command line interface: `setup`, `run`, `uninstall`,
  `calibrate`, `mic`
- `settings.py`: Loads, validates and saves `settings.json` (all tunables)
- `auto_record.py`: The noise-triggered recording engine, started by
  `cli.py run`
- `web_server.py`: Web server to access recordings (installed separately)
- `wav2csv.py`: Convert WAVE files to CSV and plot audio data
- `play.py`: Sample script to play audio files
- `record.py`: Simple example script to record WAVE files

## Dependencies

The audio recorder requires PyAudio, which requires the PortAudio package.

First, ensure you have pip and venv:

```
sudo apt install pip
sudo apt install python3-venv
```

Install the PortAudio development package:

```
sudo apt install portaudio19-dev
```

Create an isolated venv and install the required packages:

```
python3 -m venv venv
source ./venv/bin/activate
pip install -r requirements.txt
```

## Quick Start on the Raspberry Pi

From the project directory, with the venv active:

```
python cli.py setup
```

`setup` does the following:

- verifies PyAudio is importable (and prints installation instructions
  instead of installing system packages itself)
- writes `settings.json` with defaults next to the scripts, keeping an
  existing file and its hand edits intact
- generates and installs `auto_record.service` into
  `/etc/systemd/system/` using the detected user and paths, and removes a
  legacy unit from `/lib/systemd/system/` if an old install exists
- enables and starts the service
- warns when more than one input device exists, naming the `mic` command

Check the service and the automatic calibration:

```
systemctl status auto_record
tail -f auto_record_log.txt
```

The log file (next to the scripts) shows the chosen input device and the
auto-calibration line (`Baseline volume ...; noise threshold set to ...`) on
first start. `journalctl -u auto_record` only carries stdout, which the
service produces with `run --debug`.

## CLI Reference

Run any command from the project directory with the venv active.

| Command | Description |
|---|---|
| `python cli.py run` | Start the recorder engine. This is what systemd launches. |
| `python cli.py run --debug` | Same, with debug logging to stdout as well as the log file. |
| `python cli.py run --enabled` / `--disabled` | Force recording on or off. |
| `python cli.py setup` | Install `settings.json` defaults and the systemd service, enable and start it. |
| `python cli.py uninstall` | Stop, disable and remove the service. `data/` and `settings.json` are kept. |
| `python cli.py calibrate` | Interactive calibration. Pauses the service if it is running and restarts it afterwards. |
| `python cli.py mic` | List input devices, choose one, validate it can open at the configured format, and persist it. |

A bare `run` never touches the web UI's enable/disable state. Only the very
first start after setup comes up enabled; after that, restarts (including the
ones performed by `mic` and `calibrate`) respect whatever the web UI last set.
Use `--enabled` / `--disabled` to override explicitly.

## Configuration: settings.json

All settings live in `settings.json` next to the scripts (created by `setup`;
hand edit it freely):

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
  "input_device": null,
  "first_run": true
}
```

- `rate`, `channels`, `block_size`: audio format and read block size.
- `silence_stop_seconds`: how much silence ends a recording.
- `silence_write_seconds`: how much trailing silence is written to the file.
- `listen_buffer_seconds`: audio kept buffered while listening.
- `default_noise_threshold`: floor for automatic calibration.
- `noise_threshold`: the trigger level. `null` means uncalibrated.
- `input_device`: `{"name": ..., "index": ...}` chosen with `cli.py mic`.
- `first_run`: internal marker; the first `run` consumes it.

If `settings.json` is corrupted or unreadable, the recorder logs a warning and
falls back to the defaults instead of refusing to start. Saves are atomic, so
a power loss cannot leave a half-written file.

## Calibration

When `noise_threshold` is `null` at recorder start, baseline calibration runs
automatically: the engine measures about 2 seconds of background noise and
sets the threshold to five times that baseline, but never below
`default_noise_threshold` (0.1 by default). No human interaction is needed.

To set the threshold against a real sound level instead, run:

```
python cli.py calibrate
```

The interactive process needs 1 second of quiet to establish a baseline, then
asks you to make a noise at the level that should start a recording. It
measures that noise and saves the result to `settings.json`. The service is
stopped during calibration and restarted afterwards; an interrupted
calibration leaves the previous threshold untouched.

Calibration is device-specific: changing the microphone through `cli.py mic`
resets `noise_threshold` to `null`, and the recorder recalibrates on its next
start.

## Choosing the Microphone

```
python cli.py mic
```

Lists the input-capable devices with their index, channels and sample rate,
marks the current selection, validates that the chosen device can open a
stream at the configured format (2 channels, 8 kHz, 16-bit), and persists
the choice by name and index. Name matching wins at startup, so device index
shifts across reboots do not select the wrong input; the stored index is the
fallback, then the system default.

If the service is running, `mic` restarts it, which also triggers the
automatic recalibration for the new device.

## State Files

Recordings and state live in `data/`:

- `.wav` files: recordings, named by timestamp
- `.json` files: metadata for each recording (the web list is built from these)
- `.tmp` files: in-progress recordings; renamed when closed, or deleted when
  shorter than 2 seconds
- `record`: if present, recording is enabled; created/removed by the web UI
- `calibrated`: legacy calibration file from older versions; its value is
  adopted into `settings.json` once, then the file is ignored

## Web Service

The web server provides access to the recordings and the ability to enable
and disable recording. It is installed and started manually, separate from
the recorder CLI:

```
source ./venv/bin/activate
python web_server.py
```

Connect to http://localhost:3000 to see the list of recordings. Note that
there is no access control for this web server.

`web_server.py` reads the same `settings.py` paths, so it can be run from any
directory, but it does not create `data/`; run the recorder once (or
`mkdir data`) before serving. An optional unit file
`auto_record_server.service` is included; it hardcodes `User=pi` and
`WorkingDirectory=/home/pi/smon`, so edit those and install it manually if
you want the web server to start on boot:

```
sudo cp auto_record_server.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now auto_record_server
```

## Removing the Recorder Service

```
python cli.py uninstall
```

Stops, disables and removes the unit (including a legacy `/lib` install),
leaving `data/` and `settings.json` in place.

## Further Work

### Criteria to Start Recordings

The criteria for starting a recording are very simplistic. There may be better
ways to detect when to start a recording.

### Convert WAVE Files to MP3

WAVE files are large and require a great deal of storage. Applications that
collect many hours of recording would benefit from a feature that converts
WAVE files to MP3 files.

### Trigger Calibration from the Web Browser

Calibration can now be run from the CLI while the service is installed
(`python cli.py calibrate` pauses and restarts the service), but triggering
it from the web server interface would still be useful for headless setups.

## Graphing Sound Files

The `wav2csv.py` module reads a WAV file and writes a CSV file containing the
audio samples, with additional routines to create simple plots.

### Required Packages

Install the extra analysis packages (not in `requirements.txt`):

```
pip install numpy
pip install matplotlib
```

### View Audio

Run the script with the `-i` argument to python:

```
python -i wav2csv.py data/2025-01-20_16:14:25.wav
```

After the CSV file is written, the sound data is in the numpy ndarray array:

```
>>> array
array([[ -15,  -17],
       [  -6,   -8],
       [  18,   17],
       ...,
       [-122, -122],
       [-151, -150],
       [-136, -136]], shape=(27000, 2))
```

### Plot the Audio Data

```
plot_array(array)
```

![Sound Wave](./images/sound.png)

Plot only the first channel of the array:

```
plot_array(array[:,0])
```

Zoom in, plotting samples 9000 to 10000:

```
plot_array(array[9000:10000,0])
```

![Zoom in Sound Wave](./images/sound-zoom.png)

### Plot Volume

```
python
>>> import wav2csv as w
>>> blocks = w.read_data_blocks("data/2025-01-20_16:14:25.wav")
>>> volume = w.get_volume_array(blocks)
>>> w.plot_stairs(volume)
```

![Zoom in Sound Wave](./images/volume.png)

Note: `wav2csv.py` imports `auto_record`, so PyAudio must be importable for
the analysis scripts to run.

## On-Device Checklist

After `python cli.py setup` on the Pi:

1. `systemctl status auto_record` shows the service active.
2. `auto_record_log.txt` shows the input device and the
   auto-calibration threshold line.
3. If the wrong device was chosen, run `python cli.py mic`.
4. For finer threshold control, run `python cli.py calibrate`.
5. Make a noise and confirm a `.wav` + `.json` pair appears in `data/`.
6. Disable recording in the web UI, reboot, and confirm the recorder stays
   disabled (the `run` start respects the web toggle).
