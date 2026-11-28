# AGENTS.md

Sound-activated audio recorder for Raspberry Pi: a few standalone Python scripts plus systemd units. There is no package, test suite, lint/typecheck config, or CI.

## Setup and commands

- `python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt`
- PyAudio needs system PortAudio first: `sudo apt install portaudio19-dev` (Pi/Linux) or `brew install portaudio` (macOS). Plain `pip install pyaudio` fails without it.
- Recorder: `python auto_record.py [debug] [calibrate | disabled]`. `debug` adds stdout logging; `calibrate` runs interactive threshold capture and exits.
- Web UI: `python web_server.py` then open http://localhost:3000.
- WAV analysis: `python -i wav2csv.py data/<file>.wav`; requires `numpy` and `matplotlib`, which are not in `requirements.txt`.
- No test command exists. Verify with `python3 -m py_compile *.py` plus a manual run. The recorder and `record.py`/`play.py` need audio hardware; `web_server.py` and `wav2csv.py` do not.
- Code targets Python 3.9: use `typing.Union`/`Optional` rather than `X | Y` annotations (see commit 91ba461).

## Gotchas

- Run from the repo root. `data/`, log files, and `main.html` (`Jinja2Templates(directory=".")`) are all resolved relative to the current directory.
- `web_server.py` and `wav2csv.py` import `auto_record`, so PyAudio/PortAudio must be importable even for non-recording use.
- `web_server.py` does not create `data/`; without it the home page raises `FileNotFoundError`. Run the recorder once or `mkdir data` first.
- Recorder and web server coordinate only through files: the existence of `data/record` enables recording, and `data/calibrated` overrides the default `0.1` noise threshold.
- Recordings are written as `data/<name>.tmp` and renamed to `.wav` + `.json` only when closed and at least 2 seconds long; shorter ones are deleted. The web list is built from the `.json` files, not the WAVs.
- The `auto_record.py` module docstring is stale (0.25 s trigger / 5 s stop / 0.5 s buffer). Actual behavior: 2 of the last 3 blocks trigger recording (~0.125 s), 10 s of silence stops, at most 2 s of trailing silence is written, and listening buffers 1 s. Trust the constants.
- `wav2csv.write_array(filename, array)` ignores `filename` and writes to global `filename_csv`, so it only works through the CLI path.
- No `.gitignore` exists: never commit `venv/`, `data/`, `*.log`, `auto_record_log.txt`, `output.wav`, or `*.wav.csv`.
- The systemd units hardcode `User=pi` and `WorkingDirectory=/home/pi/smon`; edit them before installing (install steps are in the README).
