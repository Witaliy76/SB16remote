"""Local, translatable table of parameter labels and units.

The module sends **no** LABEL (PROTOCOL.md §3.2.3: "LABEL в записи нет"), so the
host owns every human-readable name. The key is the full id `<slot>.<id>`
(§3.2.1, decision 12: until BLOCK_DESC arrives in v0.2, labels are looked up by
full id for the fixed v1 chain).

`unit` lives here for the same reason: the DESC record has **no unit field**.
The message table in §3 summarises DESC as "id, блок, тип, единицы, min/max/…",
but the record layout in §3.2.3 lists no unit, and the 29-byte fixed part in
`proto/dfe_proto_desc.h` has no room for one. The unit therefore comes from this
table too (see the report for the doc/proto mismatch).

A parameter with no entry here is **not hidden**: the UI shows its id and its
value, because a value the user can see is better than a blank strip. Tests
measure coverage against the demo chain so a new block shows up as a gap.
"""

from __future__ import annotations

from typing import Dict, Optional, Tuple

# (label, unit). Unit "" means a bare number; None in `label` would mean "no
# translation", which we express by simply not adding the key.
Entry = Tuple[str, str]

#: Full id -> (label, unit). Grouped by slot, in chain order (D-106).
PARAM_LABELS: Dict[str, Entry] = {
    "adaptive_eq.color_db": ("Мягче — Ярче", "дБ"),
    "adaptive_eq.amount": ("Сила", "%"),
    "adaptive_eq.speed": ("Режим", ""),
    "adaptive_eq.max_boost_db": ("Предел подъёма", "дБ"),
    "adaptive_eq.max_cut_db": ("Предел среза", "дБ"),
    **{f"adaptive_eq.target_{i}_db": (f"Цель полосы {i}", "дБ") for i in range(1, 6)},
    "adaptive_eq.protect_db": ("Порог защиты", "дБ"),
    "stereo.width_pct": ("Ширина", "%"),
    "stereo.auto_pct": ("Автоматика", "%"),
    "stereo.bass_mono": ("Моно-бас", ""),
    "prelimiter.pre_gain_db": ("Усиление", "дБ"),
    "prelimiter.threshold_db": ("Порог", "дБ"),
    "prelimiter.time_s": ("Восстановление", "с"),
    "prelimiter.max_reduction_db": ("Предел снижения", "дБ"),
    "prelimiter.crossover_hz": ("Раздел", "Гц"),
    "prelimiter.attack_ratio": ("Доля атаки", ""),
    "prelimiter.diff": ("Только убранное", ""),
    "clipper.boost_max_db": ("Подъём", "дБ"),
    "clipper.character_pct": ("Чище ↔ Громче", "%"),
    "clipper.ceiling_db": ("Потолок блока", "дБ"),
    "clipper.quality": ("Качество", ""),
    "bass_punch.strength": ("Сила", "%"),
    "bass_punch.hits": ("Удары", ""),
    "bass_punch.auto": ("Автоматика", ""),
    "bass_punch.auto_s": ("Реакция", "с"),
    "mono.mode": ("Режим", ""),
    "mono.polarity": ("Полярность", ""),
    # ---- tone (dfe.eq) ------------------------------------------------------
    "tone.hpf_on": ("ФВЧ", ""),
    "tone.hpf_freq": ("Частота ФВЧ", "Гц"),
    "tone.hpf_slope": ("Крутизна ФВЧ", "дБ/окт"),
    "tone.lpf_on": ("ФНЧ", ""),
    "tone.lpf_freq": ("Частота ФНЧ", "Гц"),
    "tone.lpf_slope": ("Крутизна ФНЧ", "дБ/окт"),
    "tone.ls_on": ("Низкая полка", ""),
    "tone.ls_freq": ("Частота низкой полки", "Гц"),
    "tone.ls_gain": ("Усиление низкой полки", "дБ"),
    "tone.ls_q": ("Добротность низкой полки", ""),
    "tone.hs_on": ("Высокая полка", ""),
    "tone.hs_freq": ("Частота высокой полки", "Гц"),
    "tone.hs_gain": ("Усиление высокой полки", "дБ"),
    "tone.hs_q": ("Добротность высокой полки", ""),
    "tone.p1_on": ("Полоса 1", ""),
    "tone.p1_freq": ("Полоса 1 · частота", "Гц"),
    "tone.p1_gain": ("Полоса 1 · усиление", "дБ"),
    "tone.p1_q": ("Полоса 1 · добротность", ""),
    "tone.p2_on": ("Полоса 2", ""),
    "tone.p2_freq": ("Полоса 2 · частота", "Гц"),
    "tone.p2_gain": ("Полоса 2 · усиление", "дБ"),
    "tone.p2_q": ("Полоса 2 · добротность", ""),
    "tone.p3_on": ("Полоса 3", ""),
    "tone.p3_freq": ("Полоса 3 · частота", "Гц"),
    "tone.p3_gain": ("Полоса 3 · усиление", "дБ"),
    "tone.p3_q": ("Полоса 3 · добротность", ""),
    "tone.p4_on": ("Полоса 4", ""),
    "tone.p4_freq": ("Полоса 4 · частота", "Гц"),
    "tone.p4_gain": ("Полоса 4 · усиление", "дБ"),
    "tone.p4_q": ("Полоса 4 · добротность", ""),
    "tone.p5_on": ("Полоса 5", ""),
    "tone.p5_freq": ("Полоса 5 · частота", "Гц"),
    "tone.p5_gain": ("Полоса 5 · усиление", "дБ"),
    "tone.p5_q": ("Полоса 5 · добротность", ""),
    "tone.p6_on": ("Полоса 6", ""),
    "tone.p6_freq": ("Полоса 6 · частота", "Гц"),
    "tone.p6_gain": ("Полоса 6 · усиление", "дБ"),
    "tone.p6_q": ("Полоса 6 · добротность", ""),
    "tone.tilt_on": ("Наклон", ""),
    "tone.tilt_gain": ("Наклон · усиление", "дБ"),
    "tone.tilt_freq": ("Наклон · частота", "Гц"),

    # ---- agc2 (dfe.agc2) ----------------------------------------------------
    "agc2.crossover_hz": ("Раздел полос", "Гц"),
    "agc2.target_db": ("Цель", "дБ"),
    "agc2.low_offset_db": ("Смещение НЧ", "дБ"),
    "agc2.high_offset_db": ("Смещение ВЧ", "дБ"),
    "agc2.max_boost_db": ("Макс. подъём", "дБ"),
    "agc2.max_cut_db": ("Макс. срез", "дБ"),
    "agc2.attack_low_s": ("Атака НЧ", "с"),
    "agc2.attack_high_s": ("Атака ВЧ", "с"),
    "agc2.release_s": ("Восстановление", "с"),
    "agc2.gate_db": ("Порог шумов", "дБ"),
    "agc2.mode": ("Режим", ""),
    "agc2.ms_width_db": ("Ширина M/S", "дБ"),
    "agc2.rms_ms": ("Окно RMS", "мс"),
    "agc2.station_ramp_ms": ("Рампа станции", "мс"),
    "agc2.capture_s": ("Захват", "с"),
    "agc2.capture_speed": ("Скорость захвата", "×"),
    "agc2.silence_reset_s": ("Сброс по тишине", "с"),
    "agc2.amount": ("Глубина", "%"),
    "agc2.band_gate_db": ("Порог полосы", "дБ"),
    "agc2.band_link_db": ("Связь полос", "дБ"),

    # ---- multiband (dfe.multiband) -----------------------------------------
    "multiband.thr_1_ofs_db": ("Полоса 1 · смещение порога", "дБ"),
    "multiband.ratio_1": ("Полоса 1 · отношение", ":1"),
    "multiband.attack_1_ms": ("Полоса 1 · атака", "мс"),
    "multiband.release_1_ms": ("Полоса 1 · восст.", "мс"),
    "multiband.makeup_1_db": ("Полоса 1 · компенсация", "дБ"),
    "multiband.thr_2_ofs_db": ("Полоса 2 · смещение порога", "дБ"),
    "multiband.ratio_2": ("Полоса 2 · отношение", ":1"),
    "multiband.attack_2_ms": ("Полоса 2 · атака", "мс"),
    "multiband.release_2_ms": ("Полоса 2 · восст.", "мс"),
    "multiband.makeup_2_db": ("Полоса 2 · компенсация", "дБ"),
    "multiband.thr_3_ofs_db": ("Полоса 3 · смещение порога", "дБ"),
    "multiband.ratio_3": ("Полоса 3 · отношение", ":1"),
    "multiband.attack_3_ms": ("Полоса 3 · атака", "мс"),
    "multiband.release_3_ms": ("Полоса 3 · восст.", "мс"),
    "multiband.makeup_3_db": ("Полоса 3 · компенсация", "дБ"),
    "multiband.thr_4_ofs_db": ("Полоса 4 · смещение порога", "дБ"),
    "multiband.ratio_4": ("Полоса 4 · отношение", ":1"),
    "multiband.attack_4_ms": ("Полоса 4 · атака", "мс"),
    "multiband.release_4_ms": ("Полоса 4 · восст.", "мс"),
    "multiband.makeup_4_db": ("Полоса 4 · компенсация", "дБ"),
    "multiband.thr_5_ofs_db": ("Полоса 5 · смещение порога", "дБ"),
    "multiband.ratio_5": ("Полоса 5 · отношение", ":1"),
    "multiband.attack_5_ms": ("Полоса 5 · атака", "мс"),
    "multiband.release_5_ms": ("Полоса 5 · восст.", "мс"),
    "multiband.makeup_5_db": ("Полоса 5 · компенсация", "дБ"),
    "multiband.thr_6_ofs_db": ("Полоса 6 · смещение порога", "дБ"),
    "multiband.ratio_6": ("Полоса 6 · отношение", ":1"),
    "multiband.attack_6_ms": ("Полоса 6 · атака", "мс"),
    "multiband.release_6_ms": ("Полоса 6 · восст.", "мс"),
    "multiband.makeup_6_db": ("Полоса 6 · компенсация", "дБ"),
    "multiband.xover_1_ofs_oct": ("Раздел 1 · смещение", "окт"),
    "multiband.xover_2_ofs_oct": ("Раздел 2 · смещение", "окт"),
    "multiband.xover_3_ofs_oct": ("Раздел 3 · смещение", "окт"),
    "multiband.xover_4_ofs_oct": ("Раздел 4 · смещение", "окт"),
    "multiband.xover_5_ofs_oct": ("Раздел 5 · смещение", "окт"),
    "multiband.knee_db": ("Колено", "дБ"),
    "multiband.master_attack": ("Общая атака", "×"),
    "multiband.master_release": ("Общее восстановление", "×"),
    "multiband.quality": ("Качество", ""),

    # ---- limiter (dfe.limiter) ---------------------------------------------
    "limiter.ceiling_db": ("Потолок", "дБ"),
    "limiter.lookahead_ms": ("Упреждение", "мс"),
    "limiter.release_ms": ("Восстановление", "мс"),
    "limiter.hold_ms": ("Удержание", "мс"),

    # ---- out (pseudo-slot) --------------------------------------------------
    "out.loud_on": ("Тонкомпенсация", ""),
    "out.loud_bass_db": ("Тонкомпенсация · НЧ", "дБ"),
    "out.loud_high_db": ("Тонкомпенсация · ВЧ", "дБ"),
    "out.loud_bass_hz": ("Тонкомпенсация · частота НЧ", "Гц"),
    "out.loud_high_hz": ("Тонкомпенсация · частота ВЧ", "Гц"),
    "out.loud_start_db": ("Тонкомпенсация · начало", "дБ"),
    "out.loud_full_db": ("Тонкомпенсация · полная", "дБ"),
    "out.norm_on": ("Нормализация", ""),
    "out.norm_target_lufs": ("Цель нормализации", "LUFS"),
    "out.norm_max_db": ("Макс. подъём", "дБ"),
    "out.norm_fast_db_s": ("Быстрая скорость", "дБ/с"),
    "out.norm_fast_s": ("Быстрый интервал", "с"),
    "out.norm_slow_db_s": ("Медленная скорость", "дБ/с"),
    "out.norm_deadzone_db": ("Зона нечувствительности", "дБ"),
    "out.norm_capture_silence_s": ("Захват тишины", "с"),
    "out.norm_silence_reset_s": ("Сброс по тишине", "с"),
    "out.norm_regate_s": ("Повторный захват", "с"),
    "out.norm_jump_lu": ("Скачок громкости", "LU"),
    "out.norm_jump_s": ("Длительность скачка", "с"),
    "out.norm_fast_down_db_s": ("Быстрое снижение", "дБ/с"),
    "out.norm_reset_ramp_ms": ("Рампа сброса", "мс"),
    "out.night_on": ("Ночной режим", ""),
    "out.night_thr_db": ("Ночной · порог", "dBFS"),
    "out.night_ratio": ("Ночной · отношение", ":1"),
    "out.night_max_db": ("Ночной · макс.", "дБ"),
    "out.night_attack_ms": ("Ночной · атака", "мс"),
    "out.night_release_ms": ("Ночной · восст.", "мс"),
    "out.night_gate_db": ("Ночной · шумовой порог", "dBFS"),
    "out.night_full_db": ("Ночной · полная", "дБ"),
    "out.lufs_mode": ("Режим LUFS", ""),
}

#: Column titles in chain order (D-106). Keys are slot names from DSP_DESC.
SLOT_TITLES: Dict[str, str] = {
    "adaptive_eq": "Адаптивный EQ",
    "stereo": "Стерео",
    "prelimiter": "Пред-лимитер",
    "clipper": "Плотность",
    "bass_punch": "Ударный бас",
    "mono": "Моно",
    "tone": "Тон / EQ",
    "agc2": "AGC2",
    "multiband": "Мультибенд",
    "limiter": "Лимитер",
    "out": "Выход",
}

#: The chain the pult knows how to order (D-106). A slot outside this list is
#: still shown, as a generic column after these, in the model's own order.
CHAIN_ORDER: Tuple[str, ...] = ("mono", "adaptive_eq", "tone", "agc2", "multiband", "bass_punch", "stereo", "prelimiter", "clipper", "limiter", "out")


def label_for(full_id: str) -> Optional[str]:
    """Translated label, or None when this id has no entry."""
    entry = PARAM_LABELS.get(full_id)
    return entry[0] if entry else None


def unit_for(full_id: str) -> str:
    """Unit for a full id; "" when nothing is known (never a guess)."""
    entry = PARAM_LABELS.get(full_id)
    return entry[1] if entry else ""


def slot_title(slot_name: str) -> str:
    """Column title; an unknown slot keeps its own name rather than a fake one."""
    return SLOT_TITLES.get(slot_name, slot_name)


def display_name(full_id: str) -> str:
    """Label when translated, otherwise the raw id — never an empty string."""
    return label_for(full_id) or full_id


def missing_labels(full_ids) -> Tuple[str, ...]:
    """Ids with no label entry, for the coverage test and the support log."""
    return tuple(sorted(i for i in full_ids if i not in PARAM_LABELS))
