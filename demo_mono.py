"""Start the pult on the demo module: python demo_mono.py (no serial device).

Mono is a regular part of the demo module now (demo_chain, demo_module), so this
is only a shortcut for ``app.py --demo --v1 --volume-on-subscribe``.
"""

if __name__ == "__main__":
    import app

    raise SystemExit(app.main(["--demo", "--v1", "--volume-on-subscribe"]))
