"""RED probe: b99a479 bridge.py + param_write.py via shadowed import path."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

BASE = "b99a4796541b361eb1df4be96695c69a4fd726a6"
ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"


def main() -> int:
    tmpdir = Path(tempfile.mkdtemp(prefix="fix3_b99_"))
    for name in ("bridge.py", "param_write.py"):
        text = subprocess.check_output(
            ["git", "-C", str(ROOT), "show", f"{BASE}:{name}"],
            text=True,
            encoding="utf-8",
        )
        (tmpdir / name).write_text(text, encoding="utf-8")

    code = """
import sys
from pathlib import Path
tmpdir = Path(sys.argv[1])
root = Path(sys.argv[2])
sys.path.insert(0, str(root / "tests"))
sys.path.insert(0, str(root))
sys.path.insert(0, str(tmpdir))
from pult_param_fix3_generation_e2e import run_refuse_refuse_write_probe
r = run_refuse_refuse_write_probe()
print("FIX3 generation RED on %s:" % sys.argv[3])
if r.get("error"):
    print("  probe_error: FAIL —", r["error"])
    sys.exit(1)
if r.get("mismatch"):
    print("  generation_mismatch: FAIL — bridge generation=%s coalescer generation=%s"
          % (r.get("bridge_gen"), r.get("co_gen")))
if r.get("pending_after_ack"):
    print("  bridge_pending_after_ack: FAIL — status still pending after ACK/PARAM")
if not r.get("mismatch") and not r.get("pending_after_ack"):
    print("FAIL expected generation defect on base")
    sys.exit(1)
print("OK fix3 generation red probe")
sys.exit(0)
"""
    proc = subprocess.run(
        [sys.executable, "-c", code, str(tmpdir), str(ROOT), BASE],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    sys.stdout.write(proc.stdout or "")
    sys.stderr.write(proc.stderr or "")
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())