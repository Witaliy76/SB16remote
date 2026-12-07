# SB16remote

Universal desktop control application for SB16 and compatible DSP devices.

## Architecture

- Protocol-driven device discovery, control, state synchronization and telemetry.
- Generic controls generated from DSP parameter descriptors.
- Specialized visualizations registered locally by DSP block type.
- No executable UI code is received from devices.

Initial desktop shell target: Python + pyserial + pywebview. The frontend can use local HTML/CSS/JavaScript components.

## Documentation

Protocol DFE v1.0 is maintained in [Witaliy76/DFE_proto](https://github.com/Witaliy76/DFE_proto/blob/main/docs/PROTOCOL.md).
