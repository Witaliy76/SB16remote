"""Run HW-FIX-3 GREEN checks."""

from __future__ import annotations

import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
STORE = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\docs"
)
OUT = STORE / "pult-hw-fix-3-test-green.txt"

HEAD = subprocess.check_output(
    ["git", "rev-parse", "HEAD"], cwd=ROOT, encoding="utf-8"
).strip()


def run() -> int:
    lines: list[str] = [
        f"HW-FIX-3 GREEN run @ HEAD {HEAD}",
        f"Python {sys.version.split()[0]}",
        "",
    ]
    exit_code = 0

    for label, cmd in [
        ("node tests/pult_hw_fix3_tone_eq_geometry.js", ["node", str(ROOT / "tests" / "pult_hw_fix3_tone_eq_geometry.js")]),
        ("node tests/pult_hw_fix3_tone_no_dup_dom.js", ["node", str(ROOT / "tests" / "pult_hw_fix3_tone_no_dup_dom.js")]),
        ("node tests/pult_hw_fix3_tone_coverage.js", ["node", str(ROOT / "tests" / "pult_hw_fix3_tone_coverage.js")]),
        ("node tests/pult_hw_fix3_gui_actions.js", ["node", str(ROOT / "tests" / "pult_hw_fix3_gui_actions.js")]),
        ("python tests/run_pult_hw_fix3_red.py", [sys.executable, str(ROOT / "tests" / "run_pult_hw_fix3_red.py")]),
        ("python tests/hw_fix3_webview_probe.py", [sys.executable, str(ROOT / "tests" / "hw_fix3_webview_probe.py")]),
        ("python tests/pult_hw_fix3_gui_webview.py", [sys.executable, str(ROOT / "tests" / "pult_hw_fix3_gui_webview.py")]),
        ("unittest test_pult_hw_fix3", [sys.executable, "-m", "unittest", "tests.test_pult_hw_fix3", "-v"]),
    ]:
        proc = subprocess.run(
            cmd,
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        if "hw_fix3_webview_probe" in label:
            time.sleep(2)
        lines.append(f"--- {label} ---")
        lines.append(f"exit_code={proc.returncode}")
        if proc.stdout:
            lines.append(proc.stdout.rstrip())
        if proc.stderr:
            lines.append(proc.stderr.rstrip())
        if proc.returncode != 0 and exit_code == 0:
            exit_code = proc.returncode

    lines.append("")
    lines.append("OVERALL: PASS" if exit_code == 0 else f"OVERALL: FAIL (exit {exit_code})")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(run())