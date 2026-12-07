# SB16remote

Universal desktop control application for SB16 and compatible DSP devices.

## Architecture

- Protocol-driven device discovery, control, state synchronization and telemetry.
- Generic controls generated from DSP parameter descriptors.
- Specialized visualizations registered locally by DSP block type.
- No executable UI code is received from devices.
- No 60-day runtime limiter or enforcement logic.

Initial desktop shell target: Python + pyserial + pywebview. The frontend can use local HTML/CSS/JavaScript components.

## Documentation

- [SB16 Universal DSP Control Protocol v1.0 — draft](docs/PROTOCOL.md)

The protocol file mirrors the canonical draft in [Witaliy76/SB16](https://github.com/Witaliy76/SB16/blob/main/docs/PROTOCOL.md). Keep both copies synchronized.
