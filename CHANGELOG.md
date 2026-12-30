# SB16remote

## Unreleased
- Peaks / Limiter combines optional pre-limiting and density processing with the always-on limiter. Mode changes wait for confirmed block states.
- Preview with `python app.py --demo --v1 --demo-peaks all`. Use `pre`, `both` or `none` for alternative demo configurations.
- Volume and balance faders ignore presses until the page is laid out. The demo module accepts volume changes in the v1 mode.
- Adaptive EQ rounds numeric inputs to the parameter step. Enter or leaving the field applies a valid value once. Escape cancels.
- Hide native spinners and draw a separate five-minute median marker for each band.
- Explain Multiband Knee in Russian and English.
- Stereo / Mono and Bass Punch share a fixed dashboard layout on supported and older devices. Run `python app.py --demo --demo-new-cards` for the synthetic preview.
