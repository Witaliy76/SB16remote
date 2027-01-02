[Русский](README.md) · **English**

# SB16remote

**Studio Green · 2027.01.02 · 2 January 2027 · Witaliy76**

SB16remote controls the [SB16 audio processor](https://github.com/Witaliy76/SB16). Connect the module over USB, play a familiar track on your I²S source and adjust the sound as you listen. The module handles audio processing.

The new features, including the spectrum and I²S panel, require **SB16 firmware 0.5.0**.

> **Important. Updating from any version earlier than 0.5.0 erases the settings and presets on the module.** Write down your settings or take screenshots before flashing.

[SB16 firmware](https://github.com/Witaliy76/SB16/releases/latest) · [Install in your browser](https://witaliy76.github.io/SB16/)

Firmware archives no longer include the controller. [Download SB16remote for Windows x64 separately](https://github.com/Witaliy76/SB16remote/releases/latest/download/SB16remote-Windows-x64.zip).

[Firmware and wiring guide in Russian](https://github.com/Witaliy76/SB16/blob/main/docs/FLASHING.md) · [English SB16 guide](https://github.com/Witaliy76/SB16/blob/main/README.en.md)

**Language** · Use the menu next to About to select English, Русский or Automatic. The controller remembers your choice. You can switch languages while an editor is open.

![Studio Green dashboard with EQ and processing meters](docs/images/Dashboard-en.png)

These screenshots show **Demo** mode with simulated readings. When connected, the controller gets parameters, meter readings and the frequency response from the module.

## What's new in 2027.01.02

- **Device presets.** Select, save, rename or delete presets in the header. An orange dot marks unsaved changes. Wait for “Saved” before disconnecting power.
- **Stereo+** adjusts the width of the stereo image. **Bass Punch** adds impact to bass hits.
- **Adaptive EQ** gradually balances five frequency bands when stations change. Set the correction strength and preferred tone.
- **Peaks / Limiter.** The pre-limiter controls low and high peaks separately. Density mode uses a clipper to trim short peaks. The final limiter stays active in all three modes.
- **Spectrum** shows signal levels by frequency behind the EQ curve. Open **I²S** to check clocks and wiring or switch click repair on or off.

![I²S panel and simulated wiring results](docs/images/I2S-en.png)

[Release checks and limitations](docs/RELEASE_2027.01.02.md#english)

## Quick start

1. Extract the ZIP and run **SB16remote.exe**. Python is not required.
2. Requires Windows 10 or 11 (x64) and [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). If it is missing, the controller offers to open Microsoft’s download page. The build is unsigned and may trigger a SmartScreen warning.
3. Close the flasher and serial monitor. On dual-port boards, use the **USB** connector (native USB Serial/JTAG) with a data cable. Select the module’s port if automatic connection fails.
4. Lower the amplifier volume, start playback and check the Output meters. Open **Settings ›** on a card. Wait for module confirmation after each change. Select **Close ×** or press Esc to return to the dashboard.

To try the controller without hardware, open PowerShell in the extracted folder.

```powershell
.\SB16remote.exe --demo --volume-on-subscribe --demo-new-cards --demo-adaptive-eq --demo-peaks all
```

## Controls and meters

### Tone / EQ

![Eight EQ sections with HPF, Tilt and LPF](docs/images/EQ-Panels-en.png)

Adjust frequency, gain and Q for six parametric bands. The other two sections are low and high shelves. Drag a graph point vertically for gain or horizontally for frequency. For precise changes, type a value and press Enter.

- **Double-click** a fader or its dB value to reset that band’s gain to zero. Editing a disabled band leaves it disabled.
- **HPF** cuts low rumble. **LPF** softens the top end. For fine frequency adjustments, focus the control and hold Shift while scrolling.
- **Tilt** shifts the overall balance. Move left for a warmer sound or right for a brighter one.

### AGC

![AGC in Mid/Side mode](docs/images/AGC-MS-en.png)

AGC lifts quiet passages and controls loud ones. Reduce **Amount** if the volume pumps noticeably. **Linked** shows low and high correction. In **M/S** each range has a Mid meter for the common signal and a Side meter for the difference between channels. Boost appears above zero and attenuation below.

### Multiband

![Six active bands in HQ mode](docs/images/MB-6-en.png)

Tame bass hits independently of vocals. **Eco** uses three bands, **Normal** four and **HQ** six. Compare **IN** and **OUT** to see how levels change. **GR** shows gain reduction in each band.

> The dashboard **Compression** control updates active thresholds one at a time. If only some writes are confirmed, check each threshold before adjusting again. Accepted changes remain in effect.

### Peaks / Limiter

![Peak limiting and gain reduction](docs/images/Limiter-en.png)

**Ceiling** sets the limiter output limit. **GR** shows how much the limiter reduces peaks. Some modules require the limiter to stay enabled.

### Output

![Output meters and volume controls](docs/images/Output-en.png)

**Normalization** matches average loudness across sources. **Loudness** maintains bass and treble at low volume. **Night Mode** reduces sudden jumps between quiet speech and loud jingles.

## Tips and diagnostics

- Hover over a meter or control for a hint at the bottom of the window.
- **Edit history** shows recent parameter changes and module replies. **Logs** opens the event log.
- **About** shows build and module information. Turn the amplifier down before comparing with Bypass if levels differ substantially.

## Running from source

On Windows with Python 3.14 and WebView2, open PowerShell in the project root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --demo --v1 --volume-on-subscribe --demo-new-cards --demo-adaptive-eq --demo-peaks all
```

To connect to a board, run `.\.venv\Scripts\python.exe app.py --v1`. To build the executable, activate the environment, install PyInstaller and run `.\Build-Studio.cmd`.

The controller builds its UI from the device description. Python manages the session and confirmed state. HTML, CSS and JavaScript render the interface. Firmware capabilities determine which features and writes are available.

[DFE protocol v1.0](https://github.com/Witaliy76/DFE_proto/blob/main/docs/PROTOCOL.md) · [REV 7 wiring diagram](https://github.com/Witaliy76/SB16/blob/main/docs/SB16-I2S-Source-REV7.png)

## License

[MIT License](LICENSE) · Copyright © 2026 Witaliy76. The [SB16 firmware terms](https://github.com/Witaliy76/SB16/blob/main/LICENSE) are separate.

The Windows ZIP includes LICENSE, [third-party notices](THIRD_PARTY_NOTICES.md) and license texts in LICENSES.
