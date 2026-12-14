"""User-authored learning facts. Storage is handled by profile_store."""

import re
import time
from typing import Any, Dict, List, Optional

from app.core.profile_store import load_profile, save_profile  # legacy imports

# Match declarations at clause boundaries. Examples, questions, assistant text
# and one-off instructions such as 请用 Python solve this are not preferences.
_RULES = (
    ("goal", "subject", r"(?:我的学习目标是|我的目标是|我想学习?|我要学习?|我打算学(?:习)?)"),
    ("preference", "style", r"(?:我(?:更|比较)?喜欢|我偏好|以后请用|我希望你以后用)"),
    ("skill_state", "topic", r"我(?:还是|仍然|还)?(?:不太理解|不理解|不懂|不太会|不会|没弄懂|不明白)"),
    ("skill_state", "topic", r"我(?:现在|已经)?(?:掌握了|理解了|学会了|弄懂了|搞懂了)"),
    ("misconception", "topic", r"我(?:总是|容易|经常)混淆"),
    ("progress", "milestone", r"我(?:已经)?(?:学完了?|完成了)"),
)


def extract_learning_facts(
    user_text: str, assistant_text: str, source: str, *, task_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """Only explicit user evidence can change the portrait. Keep the old call signature."""
    cards = []
    text = re.sub(r"```[\s\S]*?(?:```|$)", "", user_text or "")
    for clause in re.split(r"[，,。！!；;\n]", text):
        clause = clause.strip()
        if not clause or re.search(r"[?？]|(?:吗|么|呢)$", clause):
            continue
        for kind, key, prefix in _RULES:
            match = re.fullmatch(prefix + r"\s*([^，,。！？\n]{1,42})", clause)
            if not match:
                continue
            value = match.group(1).strip(" ：:。")
            if not value or value.startswith(("自动", "再", "让", "去", "忘记", "把", "被", "影响")):
                break
            fields = {key: value}
            if kind == "skill_state":
                fields["level"] = "weak" if re.search("不|没", match.group(0)[:match.start(1)]) else "mastered"
            cards.append({
                "type": "learning_fact",
                "fact_type": kind,
                "fields": fields,
                "task_id": None if kind == "preference" else task_id,
                "source": source,
                "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            })
            break
    return cards


def _identity(card: dict) -> tuple:
    """An explicit correction supersedes the old state for this topic and goal."""
    kind = card.get("fact_type")
    fields = card.get("fields") or {}
    if kind == "skill_state":
        key = str(fields.get("topic", "")).strip().casefold()
    elif kind in {"goal", "preference"}:
        key = kind
    else:
        key = str(sorted(fields.items()))
    return card.get("task_id"), kind, key


def upsert_cards(profile: Dict[str, Any], new_cards: List[Dict[str, Any]]) -> Dict[str, Any]:
    cards = list(profile.get("cards") or [])
    for new in new_cards:
        identity = _identity(new)
        cards = [card for card in cards if _identity(card) != identity]
        cards.append(new)
    profile["cards"] = cards
    return profile


def profile_summary(profile: Dict[str, Any], max_items: int = 6, *, task_id: Optional[str] = None) -> str:
    """Unscoped legacy facts stay available for management, never guessed into a goal."""
    lines = []
    for card in profile.get("cards") or []:
        kind = card.get("fact_type")
        if card.get("task_id") != task_id and not (kind == "preference" and not card.get("task_id")):
            continue
        lines.append(f"- {kind}: {str(card.get('fields', {}))[:120]}")
    return "\n".join(lines[-max_items:])
