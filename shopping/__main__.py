"""Local JSON-in/JSON-out entrypoint for the shopping module."""

import argparse
import json
from pathlib import Path
import sys

from .compare import InputError, compare, verify_handoff
from .deals import plan_deal
from .planner import plan


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("compare", "verify-handoff", "plan-deal", "plan"))
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        data = json.loads(args.input.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise InputError("expected an input object")
        source = data.get("data_source")
        if source not in ("fixture", "browser"):
            raise InputError("data_source must be fixture or browser")
        now = data.get("now") if source == "fixture" else None
        if source == "fixture" and type(now) is not int:
            raise InputError("fixture requires fixed now")
        if args.command == "plan-deal":
            result = plan_deal(data)
        elif args.command == "plan":
            result = plan(data, now=now)
        elif args.command == "compare":
            result = compare(data.get("request"), data.get("offers"),
                             checks=data.get("checks"), now=now, data_source=source)
        else:
            result = verify_handoff(data.get("request"), data.get("selected"), data.get("preview"), now=now)
        payload = {"ok": True, "data": {**result, "data_source": source}}
    except (OSError, UnicodeError, ValueError) as exc:
        payload = {"ok": False, "error": {"code": "invalid_input", "message": str(exc)}}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
