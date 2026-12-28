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

Nothing here talks to a port and nothing here builds a wire payload. Whether a
control is locked is a flag (``read_only``): the bridge decides from the link
role and the parameter flags, and only ``set_param`` sends SET_PARAM.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import codec
import labels
import param_write
import proto_v1

# Value formatting. The model always carries f32 (§3.2.3 `value_size` 4), and the
# UI only needs enough digits to see a change, not to round-trip the float.
MAX_DECIMALS = 2


def _decimals(param: codec.ParamDesc) -> int:
    """Decimals that make `step` visible without noise.

    A DESC PRECISION field (§8) wins when the module sent one.

    Otherwise derived from `step` when the block declares one (§3.2.3: "шаг 0 — не задан").
    A step of 1 is an integer control and gets no decimals; a step of 0.5 needs
    one, 0.1 needs one, 0.01 needs two. With no step at all, the range decides, so
    a 10…500 Hz control does not print eight digits.
    """
    precision = getattr(param, "precision", None)
    if precision is not None:
        return max(0, min(6, int(precision)))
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
    param: codec.ParamDesc,
    value: Optional[float],
    *,
    locked: bool,
    protected: bool,
) -> Dict[str, object]:
    label = labels.label_for(param.param_id)
    unit = labels.unit_for(param.param_id)
    desc_label = str(getattr(param, "label", "") or "")
    desc_unit = str(getattr(param, "unit", "") or "")
    if not label and desc_label:
        label = desc_label
    if not unit and desc_unit:
        unit = desc_unit
    widget = getattr(param, "ui_widget", None)
    precision = getattr(param, "precision", None)
    return {
        "index": int(param.index),
        "id": param.param_id,
        # display_name() never returns "", so an unlabelled parameter shows its
        # id instead of vanishing (step 2-2 requirement).
        "name": label if label else param.param_id,
        "has_label": bool(label),
        "unit": unit,
        "desc_label": desc_label,
        "desc_unit": desc_unit,
        "widget": None if widget is None else int(widget),
        "ui_flags": int(getattr(param, "ui_flags", 0) or 0),
        "precision": None if precision is None else int(precision),
        "requires_restart": bool(int(param.flags) & proto_v1.PARAM_FLAG_REQUIRES_RESTART),
        "type": param.type,
        "type_name": param.type_name,
        "scale": param.scale,
        "advanced": bool(param.is_advanced),
        "min": float(param.min),
        "max": float(param.max),
        "step": float(param.step),
        **({"default": float(param.default)} if param.param_id.startswith("adaptive_eq.") else {}),
        "enum": list(param.enum_items),
        "value": None if value is None else float(value),
        "text": format_value(param, value),
        # The page disables a control when this is true. A locked control is
        # the contract (role, READ_ONLY, hidden, service), not a missing feature.
        "read_only": bool(locked),
        # Limiter and out are confirmed by PARAM; the gesture is not the value.
        "protected": bool(protected),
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


def build_columns(model, *, can_write: bool = False) -> List[Dict[str, object]]:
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
        protected = slot_name in param_write.PROTECTED_SLOTS
        entries = []
        for param in params:
            value = model.value(param.index)
            locked = param_write.rejection(
                param.param_id, int(param.flags), role=proto_v1.ROLE_CONTROLLER, can_write=can_write,
            ) is not None
            entries.append(_param_entry(param, value, locked=locked, protected=protected))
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
                "read_only": all(bool(e["read_only"]) for e in entries),
                "protected": protected,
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


def build_model_payload(model, *, can_write: bool = False) -> Dict[str, object]:
    """The JSON the page fetches once per epoch: columns plus identity."""
    columns = build_columns(model, can_write=can_write)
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
        "read_only": not any(
            not p.get("read_only") for col in columns for p in col["params"]
        ),
    }
