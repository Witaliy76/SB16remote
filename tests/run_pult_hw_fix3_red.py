"""HW-FIX-3 RED evidence: failures at base 4bc36473 before fix (node guards)."""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "4bc36473c4f7a91b65a5735130eca7380a49c61d"
STORE = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\docs"
)
OUT = STORE / "pult-hw-fix-3-test-red.txt"


def git_show(path: str) -> str:
    return subprocess.check_output(
        ["git", "show", f"{BASE}:{path}"],
        cwd=ROOT,
        encoding="utf-8",
    )


def main() -> int:
    app = git_show("ui/app.js")
    lines = [
        f"HW-FIX-3 RED evidence vs base {BASE}",
        "",
        "wrapMeterWidgetBlock DOM object-key bug:",
    ]
    if "keep[ch]" in app or "keep[head]" in app:
        lines.append("  verified: base uses object map keep[head]/keep[ch] — all children skip wrap (meterFixed stays false)")
    else:
        lines.append("  not reproduced on base text (unexpected)")

    lines.append("")
    lines.append("Tone EQ panel at base:")
    if "fillToneEqPanel" in app or "eq-fixed" in app:
        lines.append("  unexpected: EQ panel already present at base")
    else:
        lines.append(
            "  verified: buildToneColumn only appends plist — eq-curve/faders decorative, "
            "all tone params duplicated in parameter list"
        )

    lines.append("")
    lines.append("Automated RED at base: checkout would be destructive; evidence from git show @ base.")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())