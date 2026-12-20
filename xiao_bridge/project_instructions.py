"""Explicit instruction bundle for hosts that don't auto-load repository guidance."""

from pathlib import Path


def bundle(workspace: Path, skill: str) -> str:
    root = (workspace / "AGENTS.md").read_text(encoding="utf-8-sig").strip()
    text = (workspace / ".agents" / "skills" / skill / "SKILL.md").read_text(encoding="utf-8-sig")
    pieces = text.split("---\n", 2)
    if not root or len(pieces) != 3 or pieces[0] or not pieces[2].strip():
        raise ValueError("项目根规则或角色技能为空／格式无效")
    if len(root.encode()) + len(pieces[2].encode()) > 32_768:
        raise ValueError("项目规则与角色技能超出本地载入限额")
    return f"项目根规则（AGENTS.md）：\n{root}\n\n本轮角色技能（{skill}）：\n{pieces[2].strip()}"
