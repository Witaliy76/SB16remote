"""Build the UI column model from a v0.1 ``model_session.Model``.

Why this exists as its own module:

* the model holds frozen dataclasses and a tuple of ``ParamDesc`` — that is not
  JSON, and the UI state dict is serialized by pywebview's ``js_api`` on every
  poll. So the bridge keeps the model aside and this module turns it into plain
  dicts **once per epoch**, not per poll;
* the shape the page needs is a column list, not a flat parameter list: slot
  order, per-column parameter list, label/unit from the local table, an
  ``advanced`` flag for the per-column "Показать дополнительно" control, and the
  value already formatted for its type (ENUM item text, BOOL on/off, number with
  its unit).

Nothing here talks to a port and nothing here builds a write. There is no code
path in this module that could produce a ``DSP_SET_PARAM`` payload; the step has
no SET_PARAM at all.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import codec
import labels

# Value formatting. The model always carries f32 (§3.2.3 `value_size` 4), and the
# UI only needs enough digits to see a change, not to round-trip the float.
MAX_DECIMALS = 2


def _decimals(param: codec.ParamDesc) -> int:
    """Decimals that make `step` visible without noise.

    Derived from `step` when the block declares one (§3.2.3: "шаг 0 — не задан").
    A step of 1 is an integer control and gets no decimals; a step of 0.5 needs
    one, 0.1 needs one, 0.01 needs two. With no step at all, the range decides, so
    a 10…500 Hz control does not print eight digits.
    """
    step = param.step
    if step > 0.0:
        if abs(step - round(step)) < 1e-9:
            return 0  # integer step
        d = 1
        s = step * 10.0
        while d < MAX_DECIMALS and abs(s - round(s)) > 1e-9:
            s *= 10.0
            d += 1
        return d
    span = abs(param.max - param.min)
    if span >= 100.0:
        return 0
    if span >= 10.0:
        return 1
    return MAX_DECIMALS


def format_value(param: codec.ParamDesc, value: Optional[float]) -> str:
    """The value as the strip shows it: enum text, on/off, or a number.

    ``None`` (no value from DSP_STATE) renders as an em dash — the same neutral
    placeholder step 4a uses, so a missing value never looks like a real zero.
    """
    if value is None:
        return "—"
    if param.type == codec.PARAM_TYPE_ENUM:
        idx = int(round(value))
        if 0 <= idx < len(param.enum_items):
            return param.enum_items[idx]
        return str(idx)
    if param.type == codec.PARAM_TYPE_BOOL:
        return "вкл" if value >= 0.5 else "выкл"
    text = f"{value:.{_decimals(param)}f}"
    # "-0.00" is noise; show "0.00" instead.
    if text.startswith("-") and float(text) == 0.0:
        text = text[1:]
    return text


def _param_entry(
    param: codec.ParamDesc, value: Optional[float]
) -> Dict[str, object]:
    label = labels.label_for(param.param_id)
    unit = labels.unit_for(param.param_id)
    return {
        "index": int(param.index),
        "id": param.param_id,
        # display_name() never returns "", so an unlabelled parameter shows its
        # id instead of vanishing (step 2-2 requirement).
        "name": label if label else param.param_id,
        "has_label": bool(label),
        "unit": unit,
        "type": param.type,
        "type_name": param.type_name,
        "scale": param.scale,
        "advanced": bool(param.is_advanced),
        "min": float(param.min),
        "max": float(param.max),
        "step": float(param.step),
        "enum": list(param.enum_items),
        "value": None if value is None else float(value),
        "text": format_value(param, value),
        # Read-only in this step: no SET_PARAM exists, so every control is
        # rendered disabled. The flag is what the page keys off.
        "read_only": True,
    }


def _expected_for_slot(slot_name: str) -> List[Dict[str, str]]:
    """Parameters the local table expects for this slot, as id + label.

    This is what lets the page show "нет в модели" for a parameter the pult knows
    about but the module did not send. It comes from the label table, which is
    the only local knowledge of a fixed chain; an unknown slot has none, so it
    never gains fabricated rows.
    """
    prefix = slot_name + "."
    out = []
    for full_id in labels.PARAM_LABELS:
        if full_id.startswith(prefix):
            out.append({"id": full_id, "name": labels.label_for(full_id) or full_id})
    return out


def _slot_order(slot_names: Sequence[str]) -> List[str]:
    """Known chain order first (D-106), then unknown slots in the model's order."""
    known = [s for s in labels.CHAIN_ORDER if s in slot_names]
    return known + [s for s in slot_names if s not in labels.CHAIN_ORDER]


def build_columns(model) -> List[Dict[str, object]]:
    """Turn a complete model into the column list the page renders.

    ``model`` is a ``model_session.Model``. Columns are keyed by slot number from
    the protocol and carry the slot name from the full id, because v0.1 sends no
    slot table (§3.2.2 decision 5: slots are deduced from `slot` in the records).
    """
    by_slot: Dict[int, List[codec.ParamDesc]] = {}
    for param in model.params:
        by_slot.setdefault(int(param.slot), []).append(param)

    slot_names = _slot_name_per_slot(model.params)
    order = _slot_order([slot_names[k] for k in by_slot])

    columns: List[Dict[str, object]] = []
    for slot_name in order:
        slot_index = next(k for k, name in slot_names.items() if name == slot_name)
        params = by_slot.get(slot_index, [])
        if not params:
            continue
        entries = []
        for param in params:
            value = model.value(param.index)
            entries.append(_param_entry(param, value))
        advanced = sum(1 for e in entries if e["advanced"])
        columns.append(
            {
                "slot": int(slot_index),
                "slot_name": slot_name,
                "title": labels.slot_title(slot_name),
                # A column the pult knows nothing about is still shown; the page
                # renders it generically (label = id, no bespoke widgets).
                "known": slot_name in labels.CHAIN_ORDER,
                "params": entries,
                # Only for a known slot: a parameter the pult expects but the
                # module did not send is drawn as "нет в модели" (§ step 2-2).
                "expected": _expected_for_slot(slot_name),
                "param_count": len(entries),
                "advanced_count": advanced,
                "default_count": len(entries) - advanced,
                # Nothing in this step writes, so every column is read-only.
                "read_only": True,
            }
        )
    return columns


def _slot_name_per_slot(params: Sequence[codec.ParamDesc]) -> Dict[int, str]:
    """slot number -> slot name, taken from the full id (``<slot>.<id>``).

    v0.1 has no slot table: §3.2.2 decision 5 derives slots from `slot` in the
    DESC records plus `slot_count`. The name comes from the part before the
    first dot (D-039), which is exactly what §3.2.6 hashes as the slot name.
    """
    out: Dict[int, str] = {}
    for param in params:
        name = param.param_id.split(".", 1)[0] if "." in param.param_id else param.param_id
        out.setdefault(int(param.slot), name)
    return out


def build_model_payload(model) -> Dict[str, object]:
    """The JSON the page fetches once per epoch: columns plus identity."""
    columns = build_columns(model)
    return {
        "epoch": int(model.epoch),
        "proto": int(model.caps.dsp_proto_version),
        "layout_fp": int(model.layout_fp),
        "param_count": int(model.param_count),
        "slot_count": int(model.caps.slot_count),
        "feature_bits": int(model.caps.feature_bits),
        "name": model.caps.name,
        "core_version": model.caps.core_version,
        "fw_version": model.caps.fw_version,
        "columns": columns,
        "read_only": True,
    }
