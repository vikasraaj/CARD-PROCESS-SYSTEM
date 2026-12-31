"""Allow running the CLI via `python3 -m scr3310v2`."""

from .extended_atr_cli import main

if __name__ == "__main__":
    raise SystemExit(main())
