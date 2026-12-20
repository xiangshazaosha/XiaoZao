"""Optional machine-local bindings for legacy fixed-chat tools only."""

import json
from pathlib import Path
from uuid import UUID


CONFIG = Path(__file__).resolve().parents[1] / ".xiao-local" / "legacy-threads.json"


def legacy_thread(role):
    try:
        data = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        return str(UUID(str(data[role])))
    except (OSError, ValueError, KeyError, TypeError):
        # An unconfigured clone must never select another user's thread.
        return None
