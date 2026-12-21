"""Single-file Studio entry. Match Start-Studio.cmd, including in demo mode."""
import sys
import app

if __name__ == "__main__":
    raise SystemExit(app.main(["--v1", *sys.argv[1:]]))
