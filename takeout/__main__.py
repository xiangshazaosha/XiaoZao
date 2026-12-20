"""Read official web pages or compare structured takeout observations. No order actions."""

import argparse
import json
from pathlib import Path
import sys

from .quotes import InputError, compare, verify_handoff
from .web import DEFAULT_DAEMON, ENTRYPOINTS, BridgeError, KimiBridge, read_web, web_status


def main():
    parser = argparse.ArgumentParser(description="Compare takeout quotes or read official browser entrance status.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("compare", "compare observed takeout quotes"),
        ("verify-handoff", "verify a pre-order checkout preview"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("input", type=Path)
    for name, help_text in (
        ("open-web", "open or reuse the official consumer page in Kimi WebBridge"),
        ("web-status", "check the consumer page without navigating"),
        ("read-web", "read visible nearby shops or the open menu where supported"),
    ):
        command = commands.add_parser(name, help=help_text)
        command.add_argument("platform", choices=ENTRYPOINTS)
        command.add_argument("--daemon-url", default=DEFAULT_DAEMON)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        if args.command in ("open-web", "web-status"):
            result = web_status(args.platform, bridge=KimiBridge(args.daemon_url),
                                open_if_missing=args.command == "open-web")
        elif args.command == "read-web":
            result = read_web(args.platform, bridge=KimiBridge(args.daemon_url))
        else:
            result = _read_quotes(args)
        response = {"ok": True, "data": result}
    except BridgeError as exc:
        response = {"ok": False, "error": {"code": exc.code, "message": str(exc)}}
    except (OSError, UnicodeError, ValueError) as exc:
        response = {"ok": False, "error": {"code": "invalid_input", "message": str(exc)}}
    print(json.dumps(response, ensure_ascii=False, indent=2))
    return 0 if response["ok"] else 1


def _read_quotes(args):
    data = json.loads(args.input.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise InputError("expected an input object")
    source = data.get("data_source")
    if source not in ("fixture", "observed"):
        raise InputError("data_source must be fixture or observed")
    now = data.get("now") if source == "fixture" else None
    if source == "fixture" and type(now) is not int:
        raise InputError("fixture requires fixed now")
    if args.command == "compare":
        return compare(data.get("request"), data.get("quotes"), checks=data.get("checks"),
                       now=now, source=source)
    return verify_handoff(data.get("request"), data.get("selected"), data.get("preview"),
                          now=now, source=source)


if __name__ == "__main__":
    raise SystemExit(main())
