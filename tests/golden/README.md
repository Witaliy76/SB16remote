[Русский](README.ru.md) · **English**

# Golden vectors (DFE protocol v1.0, read side)

Source: `Witaliy76/DFE_proto`, tag **v1.0.0-rc1** (commit `c1340cd`),
`vectors/*.json`.

These files are **copied verbatim, update only from a DFE_proto tag**. Do not
hand-edit a vector here: a change has to come from a new DFE_proto tag, and the
copy is then replaced as a whole. `tests/test_golden_vectors.py` reads them as
they are.

Each entry carries the full `frame` and its `payload` (both hex), the header
fields, and:

- `valid` — `false`: the frame itself is correct, the payload must be rejected;
- `canonical` — `true`: encoding `fields` must give exactly these bytes;
- `fields` — expected decoded values. `device_id`, `client_id`, `preset_id`,
  `mask` and `data` are hex; empty strings are left out.

Vectors with the message `PRESET_CONTENT` are not messages: their `payload` is
raw preset content (the type `0` in the frame is a placeholder), so they are
excluded from the frame check.
