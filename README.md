# SB16remote

Universal desktop control application for SB16 and compatible DSP devices.

## Architecture

- Protocol-driven device discovery, control, state synchronization and telemetry.
- Generic controls generated from DSP parameter descriptors.
- Specialized visualizations registered locally by DSP block type.
- No executable UI code is received from devices.

Initial desktop shell target: Python + pyserial + pywebview. The frontend can use local HTML/CSS/JavaScript components.

## Documentation

- Protocol DFE v1.0 — canon: [Witaliy76/DFE_proto](https://github.com/Witaliy76/DFE_proto),
  tag [`v1.0.0-rc2`](https://github.com/Witaliy76/DFE_proto/tree/v1.0.0-rc2)
  ([PROTOCOL.md](https://github.com/Witaliy76/DFE_proto/blob/v1.0.0-rc2/docs/PROTOCOL.md),
  [PROTOCOL.en.md](https://github.com/Witaliy76/DFE_proto/blob/v1.0.0-rc2/docs/PROTOCOL.en.md)).
  `docs/PROTOCOL.md` in this repository is a pointer only — the text is not copied here.

## Requirements

- **OS:** Windows 10 or Windows 11 (owner decision 2026-12-03). Windows 10 support is
  declared by owner decision; no Windows 10 run has been performed so far.
- **Python:** 3.11 … 3.15 (checked on this machine: 3.14.8). Needed by
  `pythonnet==3.2.1` (`requires_python >=3.11,<3.16`, PyPI).
- **WebView2 Runtime** (Microsoft Edge WebView2) — required by `pywebview` on Windows.
- A hardware module is not required for the unit tests and for the demo mode.

## Install

Local venv inside the repository (not committed):

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
```

Pinned versions: `pyserial==3.5`, `pywebview==6.2.1`, `pythonnet==3.2.1` (Windows only).

## Run

Demo (no hardware, in-process fake module — **does not** open a real COM port):

```powershell
.\.venv\Scripts\python.exe app.py --demo
```

- `--volume-on-subscribe` (demo only): after an accepted `DSP_SUBSCRIBE` the fake module
  sends `DSP_VOLUME` (a planned SB change).
- `--demo-v0` (demo only): the fake module behaves like the **current v0 firmware** —
  `DSP_GET_CAPS` / `DESC` / `STATE` are unknown message types for it (`ACK UNSUPPORTED`,
  silence without `WANT_ACK`). Without this option the demo emulates **v0.1**:
  CAPS / DESC / STATE are answered per §3.2.1-3.2.4 from the table in `demo_chain.py`.
- `--v1` (demo and live): run the DFE v1.0 handshake of §1.1 before reading the model —
  `PING` → `PROTOCOL_INFO` → `DEVICE_INFO` → `SESSION_OPEN` (only if the module announces
  the SESSION feature bit). Without it the transport starts straight at `CAPS`, exactly as
  before. In the demo the fake module answers the handshake too when this is on.

Live module (when available):

```powershell
.\.venv\Scripts\python.exe app.py
```

Port: "Auto (303A:1001)" or a manual selection; changing the port restarts the transport.
The port is always opened with `dtr=False`, `rts=False` (D-094).

The pult only **reads** the v0.1 parameter model (`DSP_GET_CAPS` → `DSP_DESC` pages →
`DSP_STATE` pages); no write path exists in this stage of the UI. With `--v1` the read is
preceded by the v1.0 handshake, and its result (device name, model, firmware, session id,
granted role) is available in the bridge state as `link`.

## Module console (read-only)

- The console is a second serial port (USB-UART bridge). It is opened read-only:
  **no byte is ever written** to it, and it is opened with `dtr=False`, `rts=False`
  *before* `open()`, so the module cannot be reset.
- The pult **never** opens the console on startup: the choice is only remembered and
  preselected; connecting happens by an explicit button and confirmation dialog.
- Console failure never affects meters or volume (own thread, own port).
- Baud rate: **115200** (`CONFIG_ESP_CONSOLE_UART_BAUDRATE=115200` in the firmware
  `sdkconfig`, checked read-only).
- In demo mode the console is a fake source; no real port is opened.

## Test

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The suite is plain `unittest` and needs no hardware module. Tests that need a real
WebView2 window are skipped when the WebView2 Runtime is unavailable, so a machine
without it reports skips instead of failures.

## Port rule (D-094)

Open the module Serial/JTAG port only with `dtr=False`, `rts=False` — otherwise the
ESP32-S3 resets (`rst:0x15`).

## History

The history before 2026-12-07 is in `DSP_for_ESP`, branch `pult-app-v0` (commit `0a62e68`).
