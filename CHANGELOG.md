# SB16remote

## Unreleased
- Show an unreadable device preset slot as a read error instead of an empty slot. It cannot be applied, renamed or deleted; saving a new preset there is allowed.
- Select, save, rename and delete device presets in the header. The orange dot indicates unsaved changes. Immediate and deferred writes track the matching storage event independently of the command ACK.
- Correct preset write permissions on implicit sessions, avoid stale revisions and refresh block switches after resync. Keep volume, balance, mute, bypass and night mode independent of the selected preset.
- Compact RU/EN and port selectors, firmware and model details in connection help and About, and confirmed Loud/Night switches.
- Use `--demo-peaks clip` for the density-only extension. Reconnecting clears old peak panels and late confirmations clear stale mode warnings.
- Peaks / Limiter combines optional pre-limiting and density processing with the always-on limiter. Mode changes wait for confirmed block states.
- Preview with `python app.py --demo --v1 --demo-peaks all`. Use `pre`, `both` or `none` for alternative demo configurations.
- Volume and balance faders ignore presses until the page is laid out. The demo module accepts volume changes in the v1 mode.
- Adaptive EQ rounds numeric inputs to the parameter step. Enter or leaving the field applies a valid value once. Escape cancels.
- Hide native spinners and draw a separate five-minute median marker for each band.
- Explain Multiband Knee in Russian and English.
- Stereo / Mono and Bass Punch share a fixed dashboard layout on supported and older devices. Run `python app.py --demo --demo-new-cards` for the synthetic preview.
