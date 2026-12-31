"""Command-line utility for inspecting and testing Identiv SCR3310 V2 readers."""

from __future__ import annotations

import argparse
import json
import sys
import time

from .extended_atr_exceptions import SCR3310Error
from .extended_atr_reader import SCR3310V2Reader


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scr3310v2",
        description="Inspect and control Identiv SCR3310 V2 contact smart card readers.",
    )
    parser.add_argument(
        "--reader",
        help="Explicit PC/SC reader name (auto-detects SCR3310 V2 if omitted).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    list_p = sub.add_parser("list", help="List detected PC/SC readers.")
    list_p.add_argument("--all", action="store_true", help="Show all PC/SC readers.")

    sub.add_parser("info", help="Print full reader diagnostics as JSON.")

    led_p = sub.add_parser("led", help="Test green LED control.")
    led_p.add_argument("state", choices=["on", "off", "blink", "auto"])

    atr_p = sub.add_parser("atr", help="Connect to inserted card and print ATR hex.")
    atr_p.add_argument("--raw", action="store_true", help="Print uppercase hex only.")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "list":
            readers = SCR3310V2Reader.discover_readers(include_all=args.all)
            if not readers:
                print("No matching readers found.", file=sys.stderr)
                return 1
            for name in readers:
                print(name)
            return 0

        if args.command == "info":
            with SCR3310V2Reader(args.reader) as reader:
                print(json.dumps(reader.get_diagnostics(), indent=2))
            return 0

        if args.command == "led":
            with SCR3310V2Reader(args.reader) as reader:
                if args.state == "auto":
                    reader.set_led_fw_control(True)
                    print("LED control returned to firmware.")
                elif args.state == "on":
                    reader.set_led_fw_control(False)
                    reader.set_led(True)
                    print("LED set ON (manual mode).")
                elif args.state == "off":
                    reader.set_led_fw_control(False)
                    reader.set_led(False)
                    print("LED set OFF (manual mode).")
                elif args.state == "blink":
                    with reader.led_override():
                        for _ in range(3):
                            reader.set_led(True)
                            time.sleep(0.25)
                            reader.set_led(False)
                            time.sleep(0.25)
                    print("LED blink complete (firmware control restored).")
            return 0

        if args.command == "atr":
            reader = SCR3310V2Reader(args.reader)
            try:
                name = reader.connect(direct=False)
                atr = reader.get_atr()
                hex_atr = atr.hex(" ").upper()
                if args.raw:
                    print(hex_atr)
                else:
                    print(f"Reader: {name}")
                    print(f"ATR ({len(atr)} bytes): {hex_atr}")
            finally:
                reader.close()
            return 0

    except SCR3310Error as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
