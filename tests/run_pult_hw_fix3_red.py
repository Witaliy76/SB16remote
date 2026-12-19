"""RED: run HW-FIX-3 acceptance probe @ base 4bc36473 (must FAIL)."""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "4bc36473c4f7a91b65a5735130eca7380a49c61d"
STORE = pathlib.Path(
    r"C:\Users\plaks\AppData\Local\Cursor\AgentStores\cursor_agent_stores"
    r"\bc-48ec48ed-9930-48de-9285-8e3a21aa36ea\files\docs"
)
OUT = STORE / "pult-hw-fix-3-test-red.txt"
WT = ROOT.parent / "SB16remote-hwfix3-red-wt"


def main() -> int:
    lines = [f"HW-FIX-3 RED probe @ base {BASE}", ""]
    if WT.exists():
        subprocess.run(["git", "worktree", "remove", "--force", str(WT)], cwd=ROOT, check=False)
    mk = subprocess.run(
        ["git", "worktree", "add", "--detach", str(WT), BASE],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if mk.returncode != 0:
        lines.append("FAIL worktree create")
        lines.append(mk.stderr or mk.stdout or "")
        OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1

    env = os.environ.copy()
    env["PULT_REPO_ROOT"] = str(WT)
    probe = subprocess.run(
        [sys.executable, str(ROOT / "tests" / "hw_fix3_webview_probe.py")],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    lines.append(f"probe exit_code={probe.returncode}")
    if probe.stdout:
        lines.append(probe.stdout.rstrip())
    if probe.stderr:
        lines.append(probe.stderr.rstrip())

    subprocess.run(["git", "worktree", "remove", "--force", str(WT)], cwd=ROOT, check=False)

    if probe.returncode == 0:
        lines.append("")
        lines.append("RED_FAIL: probe passed on base (acceptance gate broken)")
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1

    lines.append("")
    lines.append("RED_OK: probe failed on base as expected")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())