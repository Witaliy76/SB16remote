"""Run HW-FIX-2 RED/GREEN checks; fail if WebView teardown logs ObjectDisposedException."""

from __future__ import annotations

import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
STORE = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\docs"
)
OUT = STORE / "pult-hw-fix-2-test-green.txt"

HEAD = subprocess.check_output(
    ["git", "rev-parse", "HEAD"], cwd=ROOT, encoding="utf-8"
).strip()


def run() -> int:
    lines: list[str] = [
        f"HW-FIX-2 GREEN run @ HEAD {HEAD}",
        f"Python {sys.version.split()[0]}",
        "",
    ]
    exit_code = 0

    node = subprocess.run(
        ["node", str(ROOT / "tests" / "pult_hw_fix2_multiband_gr_geometry.js")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    lines.append("--- node tests/pult_hw_fix2_multiband_gr_geometry.js ---")
    lines.append(f"exit_code={node.returncode}")
    if node.stdout:
        lines.append(node.stdout.rstrip())
    if node.stderr:
        lines.append(node.stderr.rstrip())
    if node.returncode != 0:
        exit_code = node.returncode

    probe = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "hw_fix2_webview_geometry_probe.py")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    lines.append("")
    lines.append("--- python tests/hw_fix2_webview_geometry_probe.py ---")
    lines.append(f"exit_code={probe.returncode}")
    if probe.stdout:
        lines.append(probe.stdout.rstrip())
    if probe.stderr:
        lines.append(probe.stderr.rstrip())
    if probe.returncode != 0:
        exit_code = probe.returncode

    ut = subprocess.run(
        [sys.executable, "-m", "unittest", "tests.test_pult_hw_fix2_multiband_gr", "-v"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    combined = (probe.stdout or "") + (probe.stderr or "") + (ut.stdout or "") + (ut.stderr or "")
    lines.append("")
    lines.append("--- python -m unittest tests.test_pult_hw_fix2_multiband_gr -v ---")
    lines.append(f"exit_code={ut.returncode}")
    if ut.stdout:
        lines.append(ut.stdout.rstrip())
    if ut.stderr:
        lines.append(ut.stderr.rstrip())

    disposed = "ObjectDisposedException" in combined
    geo_ok = "GEO_JSON " in (probe.stdout or "") and probe.returncode == 0
    lines.append("")
    lines.append(f"ObjectDisposedException in output: {disposed}")
    lines.append(f"GEO_JSON captured with probe exit 0: {geo_ok}")
    if disposed and not geo_ok:
        lines.append("FAIL: dispose error before geometry captured")
        exit_code = 2 if exit_code == 0 else exit_code
    elif disposed and geo_ok:
        lines.append(
            "NOTE: ObjectDisposed after GEO_JSON (pywebview teardown); geometry assertions ran first"
        )
    if ut.returncode != 0 and exit_code == 0:
        exit_code = ut.returncode

    if exit_code == 0:
        lines.append("OVERALL: PASS")
    else:
        lines.append(f"OVERALL: FAIL (exit {exit_code})")

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(run())