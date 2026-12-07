"""CLI and GUI entry point for AmbiSync."""

from __future__ import annotations

import argparse
import sys

from ambisync.ui import AmbiSyncApp


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ambisync", description="AmbiSync Anime & Cinema Keyboard Ambilight")
    parser.add_argument("--minimized", action="store_true", help="Launch directly into the Windows system tray")
    args = parser.parse_args(argv)

    app = AmbiSyncApp(start_minimized=args.minimized)
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
