"""Allow running as `python -m shadowshift`."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
