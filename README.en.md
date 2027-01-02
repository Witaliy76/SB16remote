[Русский](README.md) · **English**

# SB16remote

[![Controller](https://img.shields.io/github/v/release/Witaliy76/SB16remote?label=controller&color=2ea043)](https://github.com/Witaliy76/SB16remote/releases/latest)
[![Firmware](https://img.shields.io/github/v/release/Witaliy76/SB16?label=firmware&color=2ea043)](https://github.com/Witaliy76/SB16/releases/latest)
![Windows 10 / 11](https://img.shields.io/badge/Windows-10%20%7C%2011%20x64-0078d4)
![Languages: RU, EN](https://img.shields.io/badge/languages-RU%20%7C%20EN-555)
[![License MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

**The controller for the [SB16 audio processor](https://github.com/Witaliy76/SB16/blob/main/README.en.md), part of the DSP for ESP project (DFE).** The module takes audio over I²S; other sources are in development. Connect the module over USB, play some familiar music and tune the sound as you listen. You hear every change right away and see it on the meters.

**[Download for Windows x64](https://github.com/Witaliy76/SB16remote/releases/latest/download/SB16remote-Windows-x64.zip)** · [Try it without a board](#quick-start) · [Install SB16 firmware from your browser](https://witaliy76.github.io/SB16/?lang=en)

![Studio Green dashboard with EQ and processing meters](docs/images/Dashboard-en.png)

- **Every block on one screen:** equalizer, automatic tone balance, AGC, multiband, bass punch, stereo width, limiter and volume.
- **A live view of your sound:** 64-band spectrum, stereo image, levels and loudness in LUFS.
- **Presets in the module.** Tune, save and disconnect the computer: SB16 does all the processing.
- **Help where you need it.** Hover over a control for a plain-language hint at the bottom of the window.

The screenshots show **Demo** mode with simulated readings. With a board connected, the controller shows real readings from the module.

The new features, including the spectrum and I²S panel, require **SB16 firmware 0.5.0**. The controller is not included in the firmware archives. [SB16 setup guide](https://github.com/Witaliy76/SB16/blob/main/README.en.md) · [Flashing and wiring (Russian)](https://github.com/Witaliy76/SB16/blob/main/docs/FLASHING.md).

> **Important. Updating from any version earlier than 0.5.0 erases the settings and presets on the module.** Write down your settings or take screenshots before flashing.

**Language** can be changed in the menu next to About: English, Русский or Automatic. The controller remembers your choice.

## What's new in 2027.01.02.1

**[Presets on your computer](#presets-on-your-computer).** Save module presets to files and load them back. The archive includes five ready-made SB16 presets.

### Added in 2027.01.02

Each new feature is described below with a screenshot.

| New | What it is for |
| --- | --- |
| [Device presets](#presets-and-top-bar) | Keep your settings in the SB16 itself |
| [Stereo+](#stereo--mono) | Make the stereo image wider or narrower |
| [Adaptive EQ](#adaptive-eq) | Even out tonal differences between stations |
| [Spectrum](#spectrum) | See signal level by frequency |
| [Bass Punch](#bass-punch) | Bring back kick impact without raising all the bass |
| [Pre-limiter](#pre-limiter) | Stop a bass hit from ducking the whole mix |
| [Density](#density) | Make the sound louder and denser |
| [I²S line](#is-line-wiring-and-clicks) | Check wiring, monitor clocks and repair clicks |

Stereo+, Adaptive EQ, Bass Punch, the pre-limiter and Density are off in the factory presets. Turn on one at a time and compare by ear.

[Release checks and limitations](docs/RELEASE_2027.01.02.1.md#english)

## Quick start

1. Extract the ZIP and run **SB16remote.exe**. Python is not required.
2. Requires Windows 10 or 11 (x64) and [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). If it is missing, the controller offers to open Microsoft’s download page. The build is unsigned and may trigger a SmartScreen warning.
3. Close the flasher and serial monitor. On dual-port boards, use the **USB** connector (native USB Serial/JTAG) with a data cable. Select the module’s port if automatic connection fails.
4. Lower the amplifier volume, start playback and check the Output meters. Open **Settings ›** on a card. Wait for module confirmation after each change. Select **Close ×** or press Esc to return to the dashboard.

To try the controller without hardware, open PowerShell in the extracted folder.

```powershell
.\SB16remote.exe --demo --volume-on-subscribe --demo-new-cards --demo-adaptive-eq --demo-peaks all
```

## Presets on your computer

The archive contains five JSON files in `SB16-presets` next to the EXE. All five were tested on a PC at 44.1 kHz. Радио, Малая колонка and Drunken scream were written to a module with firmware 0.5.0 and read back. Only Радио and Малая колонка have been checked by ear there.

| Preset | Purpose | File |
|---|---|---|
| Витрина | Showcase with Adaptive EQ, wider stereo and loudness compensation | [default.json](ui/factory_presets/default.json) |
| Мягкий фон | Background listening with loudness compensation | [gentle.json](ui/factory_presets/gentle.json) |
| Радио | Reduces differences in volume and tone across stations | [radio.json](ui/factory_presets/radio.json) |
| Малая колонка | For a small driver around 5 cm with little output below 150 Hz. Select Mono for a single driver | [small_speaker.json](ui/factory_presets/small_speaker.json) |
| Drunken scream | Prioritizes volume and bass over fidelity | [drunken_scream.json](ui/factory_presets/drunken_scream.json) |

**Drunken scream is much louder than the others. Turn the volume down before applying it. It can burn out a weak speaker.** Renaming the preset can prevent the warning from appearing.

Select **Save to computer…** to export the preset marked ✓, or use **•••** next to any stored preset. The file contains the saved settings. **Save** in the top bar writes settings to the device.

**Load from computer…** opens the JSON picker followed by slot selection. **Load 3 SB16 presets…** replaces slots 1–3 with Радио, Малая колонка and Drunken scream in that order. Back up the presets you want to keep first. Stop playback and wait 3 seconds, or mute. Loading leaves the sound unchanged until you apply the preset.

## Controls and meters

Each card shows the main controls. **Settings ›** or the gear icon opens the rest. The button to the left of the title turns the block on or off.

### Presets and top bar

- **Presets.** There are factory presets and three of your own, which you can save, rename and delete. An orange dot marks unsaved changes. Wait for “Saved” before disconnecting power.
- **Loud** and **Night** quickly toggle loudness compensation and night mode. Their settings are in the Output card.
- **DSP** turns off all processing, including the limiter, for a before-and-after comparison. Lower the amplifier volume first because the unprocessed sound may be much louder. The module’s processor load is shown next to it.
- **I²S** opens the [line check](#is-line-wiring-and-clicks).

Volume, balance and night mode are not part of a preset. The module stores them separately.

### Stereo / Mono

![Stereo+ with goniometer, width and channel correlation](docs/images/Stereo-Plus-en.png)

**Stereo+** changes only the difference between the channels, so a centered voice stays in place. Nothing extra is lost when the result is summed to mono.

- **Width.** 0% is mono, 100% is the original width and 200% is the maximum. Widening applies above 200 Hz.
- **Auto** brings different songs to a similar width. At 0%, only the manual setting applies.
- **Mono bass** centers everything below 120 Hz.

The **goniometer** draws the stereo image of the input. A vertical line is mono, a wide cloud is a wide image. **Correlation** near +1 means the channels are similar, below zero means they are out of phase. **Mono loss** shows how much is lost when the channels are summed.

For a single speaker, select **Mono** to mix the channels. **Mono L** and **Mono R** send one channel to both speakers. If the channels are out of phase, **Polarity · Auto** reverses the right one in Mono mode.

### Adaptive EQ

![Adaptive EQ correcting five bands](docs/images/Adaptive-EQ-en.png)

One station sounds dull, another harsh. Adaptive EQ measures five bands and slowly brings them to a common balance. A bar above zero means the band is boosted, below zero means it is cut.

- **Amount** sets how much to correct. **Soft — Bright** sets the overall character.
- **Band targets** let you choose your own balance, such as more bass.
- **Max Boost** and **Max Cut** limit the correction. **Protection** quickly removes the boost if a band suddenly jumps in level.
- **Calm** changes the tone less noticeably. **Fast** adapts to a new station sooner.

### Tone / EQ

![Eight EQ sections with HPF, Tilt and LPF](docs/images/EQ-Panels-en.png)

Adjust frequency, gain and Q for six parametric bands. The other two sections are low and high shelves. Drag a graph point vertically for gain or horizontally for frequency. For precise changes, type a value and press Enter.

- **Double-click** a fader or its dB value to reset that band’s gain to zero. Editing a disabled band leaves it disabled.
- **HPF** cuts low rumble. **LPF** softens the top end. For fine frequency adjustments, focus the control and hold Shift while scrolling.
- **Tilt** shifts the overall balance. Move left for a warmer sound or right for a brighter one.

### Spectrum

![64-band spectrum behind the EQ curve](docs/images/Spectrum-en.png)

**Spectrum** in the Tone / EQ card draws the signal level from 20 Hz to 20 kHz behind the curve. It helps you find a hum or see whether a recording has any top end. It is measured after processing and before the volume control, and it does not change the sound.

- Choose the view in the EQ settings window. **64** bands show more detail, **32** look calmer and **Fill** shows the overall shape.
- Short marks above the bars hold recent **peaks**.
- The spectrum uses the right scale in dBFS. The left scale belongs to the EQ curve.

### AGC2

![AGC in Mid/Side mode](docs/images/AGC-MS-en.png)

AGC2 lifts quiet passages and controls loud ones to even out songs and stations. Reduce **Amount** if the volume pumps noticeably. **Linked** shows low and high correction. In **M/S** each range has a Mid meter for the common signal and a Side meter for the difference between channels. Boost appears above zero and attenuation below.

### Multiband

![Six active bands in HQ mode](docs/images/MB-6-en.png)

Tame bass hits independently of vocals. **Eco** uses three bands, **Normal** four and **HQ** six. Compare **IN** and **OUT** to see how levels change. **GR** shows gain reduction in each band.

> The dashboard **Compression** control updates active thresholds one at a time. If only some writes are confirmed, check each threshold before adjusting again. Accepted changes remain in effect.

### Bass Punch

![Bass Punch with hit and auto meters](docs/images/Bass-Punch-en.png)

Bass Punch detects a sudden jump in level and boosts only that. A steady hum is left alone, so the kick hits harder without making the bass boomy.

- **Strength.** 50% boosts a hit by up to 6 dB, 100% by up to 12 dB. The **Hit** meter shows the current boost.
- **Low only** responds to bass hits. **All hits** also responds to other sharp sounds, such as a snare.
- **Auto** reduces the effect when hits are already strong or there is no bass, as in speech. **Response** sets how fast it adapts.

Turning it on can lower the level by up to 3 dB. This headroom keeps the limiter from cutting the hit back down.

### Peaks / Limiter

The card has three modes: **Limiter**, **Pre-limiter** and **Density**. The final limiter works in all three. The other two add a stage before it and cannot be used together.

#### Limiter

![Peak limiting and gain reduction](docs/images/Limiter-en.png)

The last protection before the volume control, it keeps peaks below a set level. **Ceiling** sets that level. The **Limiter** meter shows how much peaks are being reduced. **Release** sets how quickly the level recovers. On the SB16 the limiter is always on.

The red **Clips** counter shows how many times overload protection was triggered. If it keeps rising, lower the ceiling or reduce the boost in other blocks.

#### Pre-limiter

![Pre-limiter with separate low and high meters](docs/images/Pre-Limiter-en.png)

On a strong kick, an ordinary limiter turns everything down and the vocal dips. The pre-limiter splits the sound into low and high bands and reduces only the part that caused the peak.

- **Threshold** sets where reduction starts. **Max reduction** sets how far it can go.
- **Crossover** is the split between low and high. **Release** sets how quickly the level recovers.
- **Difference** lets you hear what the block removes. Turn it off when you are done.

#### Density

![Density mode with the cut meter](docs/images/Density-en.png)

A clipper raises the level and trims short peaks so that the music itself masks the distortion. The sound becomes louder and denser. The **Cut** meter shows how much is removed, and the line below shows the current boost.

- **Boost limit** sets the maximum. The actual boost is automatic.
- **Cleaner ↔ Louder** sets the character. If drum hits sound harsh, move it left or lower the boost limit.
- **Quality.** Eco puts less load on the module. Normal follows the music more closely.

This mode delays the audio by about 20 ms.

### Output

![Output meters and volume controls](docs/images/Output-en.png)

- **Normalization** brings different stations to the same average loudness. The target is in LUFS: closer to zero is louder.
- **Loudness** (the **Loud** button) keeps bass and treble audible at low volume. It has no effect at full volume.
- **Night Mode** (the **Night** button) lifts quiet passages so you can follow speech without turning the volume up. It also has no effect at full volume.

The card also has the main volume, channel balance and **Mute**.

### I²S line: wiring and clicks

![I²S line panel with wiring check and click repair](docs/images/I2S-Clicks-en.png)

The **I²S** button in the top bar helps you check the link to the source if you hear crackling or no sound. It cannot tell clicks already present in a recording or broadcast from clicks caused by the wiring.

- **Clocks.** The module constantly monitors the source clocks. The dot on the button changes color on a fault, and the panel shows when the last one occurred.
- **Check wiring.** Play music and press the button. BCLK, LRCK and DIN each show **OK** (signal detected), **NO** (no signal) or **UNSURE** (inconclusive). DIN cannot be checked during silence.
- **Click repair.** The module looks for short errors of one to three samples in a row and rebuilds the sound in their place. **Detected**, **Repaired** and **Too late** show the result. Clicks are not searched for while repair is off.

> Click repair is experimental. It works at 44.1 and 48 kHz, delays the audio by about 50 ms and turns off when the module restarts. It does not repair small clicks or long dropouts, and it may sometimes mistake a sharp musical sound for a click. An audible benefit has not been confirmed yet. If the crackling is constant, check the wiring and common ground first.

## Tips and diagnostics

- Hover over a meter or control for a hint at the bottom of the window.
- **Edit history** shows recent parameter changes and module replies. **Logs** opens the event log.
- **About** shows build and module information. If the level changes sharply when you turn processing off with **DSP**, turn the amplifier down first.

Post questions, ideas and good settings in [Discussions](https://github.com/Witaliy76/SB16remote/discussions).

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
