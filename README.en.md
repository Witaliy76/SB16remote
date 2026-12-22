[Русский](README.md) · **English**

# SB16remote

**Studio Green · Preview · 22 December 2026 · Witaliy76**

SB16remote controls the [SB16 audio processor](https://github.com/Witaliy76/SB16). Connect the module over USB, play a familiar track on your I²S source and adjust the sound as you listen. The module handles audio processing.

[Download the Windows x64 ZIP](https://github.com/Witaliy76/SB16remote/releases/latest/download/SB16remote-Windows-x64.zip) · [Firmware and wiring guide in Russian](https://github.com/Witaliy76/SB16/blob/main/docs/FLASHING.md) · [English SB16 guide](https://github.com/Witaliy76/SB16/blob/main/README.en.md)

**Language** · Use the menu next to About to select English, Русский or Automatic. The controller remembers your choice. You can switch languages while an editor is open.

![Studio Green dashboard with EQ and processing meters](docs/images/Dashboard.png)

These screenshots show **Demo** mode with simulated readings. When connected, the controller gets parameters, meter readings and the frequency response from the module.

## Quick start

1. Extract the ZIP and run **SB16remote.exe**. The 2238bb77 firmware packages include an earlier controller. Use the separate ZIP above for language selection. The executable runs without Python.
2. Windows 10/11 requires [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). If it is missing, the controller offers to open Microsoft’s download page. The build is unsigned and may trigger a SmartScreen warning.
3. Close the flasher and serial monitor. On dual-port boards, use the **USB** connector (native USB Serial/JTAG) with a data cable. Select the module’s port if automatic connection fails.
4. Lower the amplifier volume, start playback and check the Output meters. Open **Параметры** (Settings) on a card. Wait for module confirmation after each change. Select **Закрыть** (Close) or press Esc to return to the dashboard.

To try the controller without hardware, open PowerShell in the extracted folder.

```powershell
.\SB16remote.exe --demo --volume-on-subscribe
```

## Controls and meters

### Tone / EQ

![Eight EQ sections with HPF, Tilt and LPF](docs/images/EQ-Panels.png)

Adjust frequency, gain and Q for six parametric bands. The other two sections are low and high shelves. Drag a graph point vertically for gain or horizontally for frequency. For precise changes, type a value and press Enter.

- **Double-click** a fader or its dB value to reset that band’s gain to zero. Editing a disabled band leaves it disabled.
- **HPF** cuts low rumble. **LPF** softens the top end. For fine frequency adjustments, focus the control and hold Shift while scrolling.
- **Tilt** shifts the overall balance. Move left for a warmer sound or right for a brighter one.

### AGC

![AGC in Mid/Side mode](docs/images/AGC-MS.png)

AGC lifts quiet passages and controls loud ones. Reduce **Amount** if the volume pumps noticeably. **Linked** shows low and high correction. In **M/S** each range has a Mid meter for the common signal and a Side meter for the difference between channels. Boost appears above zero and attenuation below.

### Multiband

![Six active bands in HQ mode](docs/images/MB-6.png)

Tame bass hits independently of vocals. **Eco** uses three bands, **Normal** four and **HQ** six. Compare **IN** and **OUT** to see how levels change. **GR** shows gain reduction in each band.

> The dashboard **Compression** control updates active thresholds one at a time. If only some writes are confirmed, check each threshold before adjusting again. Accepted changes remain in effect.

### Limiter

![Peak limiting and gain reduction](docs/images/Limiter.png)

**Ceiling** sets the limiter output limit. **GR** shows how much the limiter reduces peaks. Some modules require the limiter to stay enabled.

### Output

![Output meters and volume controls](docs/images/Output.png)

**Normalization** matches average loudness across sources. **Loudness** maintains bass and treble at low volume. **Night Mode** reduces sudden jumps between quiet speech and loud jingles.

## Tips and diagnostics

- Hover over a meter or control for a hint at the bottom of the window.
- **Действия** (Actions) shows recent parameter changes and module replies. **Логи** (Logs) opens the event log.
- **About** shows build and module information. Turn the amplifier down before comparing with Bypass if levels differ substantially.

## Running from source

On Windows with Python 3.14 and WebView2, open PowerShell in the project root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --demo --v1 --volume-on-subscribe
```

To connect to a board, run `.\.venv\Scripts\python.exe app.py --v1`. To build the executable, activate the environment, install PyInstaller and run `.\Build-Studio.cmd`.

The controller builds its UI from the device description. Python manages the session and confirmed state. HTML, CSS and JavaScript render the interface. Firmware capabilities determine which features and writes are available.

[DFE protocol v1.0](https://github.com/Witaliy76/DFE_proto/blob/main/docs/PROTOCOL.md) · [REV 7 wiring diagram](https://github.com/Witaliy76/SB16/blob/main/docs/SB16-I2S-Source-REV7.png)

## License

[MIT License](LICENSE) · Copyright © 2026 Witaliy76. The [SB16 firmware terms](https://github.com/Witaliy76/SB16/blob/main/LICENSE) are separate.
