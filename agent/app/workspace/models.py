"""工作区核心数据模型定义。"""

from dataclasses import asdict, dataclass, field
from typing import Any

ALLOWED_NOTE_TYPES = ("profile", "feedback", "goal", "episode")


@dataclass
class HealthCondition:
    """单条已确认的健康/伤病约束。"""

    part: str
    description: str
    forbidden_actions: list[str] = field(default_factory=list)
    safe_alternatives: list[str] = field(default_factory=list)
    confirmed_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class HealthProfile:
    """用户健康红线与基础运动条件（对应 HEALTH.md）。"""

    basic_info: str = ""
    equipment: list[str] = field(default_factory=list)
    conditions: list[HealthCondition] = field(default_factory=list)
    forbidden_actions: list[str] = field(default_factory=list)
    safe_alternatives: list[str] = field(default_factory=list)
    updated_at: str = ""
    raw_markdown: str = ""

    def all_forbidden_actions(self) -> list[str]:
        items: list[str] = []
        for action in self.forbidden_actions:
            cleaned = str(action).strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
        for cond in self.conditions:
            for action in cond.forbidden_actions:
                cleaned = str(action).strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
        return items

    def all_safe_alternatives(self) -> list[str]:
        items: list[str] = []
        for action in self.safe_alternatives:
            cleaned = str(action).strip()
            if cleaned and cleaned not in items:
                items.append(cleaned)
        for cond in self.conditions:
            for action in cond.safe_alternatives:
                cleaned = str(action).strip()
                if cleaned and cleaned not in items:
                    items.append(cleaned)
        return items

    def to_dict(self) -> dict[str, Any]:
        return {
            "basicInfo": self.basic_info,
            "equipment": self.equipment,
            "conditions": [c.to_dict() for c in self.conditions],
            "forbiddenActions": self.all_forbidden_actions(),
            "safeAlternatives": self.all_safe_alternatives(),
            "updatedAt": self.updated_at,
            "rawMarkdown": self.raw_markdown,
        }


@dataclass
class PlanItem:
    """单日/单项训练课表条目，直接对齐用户自定义运动名、ID 与目标分钟数。"""

    day: str
    sport: str
    target_min: int
    note: str = ""
    user_sport_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "sport": self.sport,
            "targetMin": self.target_min,
            "note": self.note,
            "userSportId": self.user_sport_id,
        }


@dataclass
class PlanData:
    """当前周期课表（对应 PLAN.md）。"""

    title: str = ""
    week_of: str = ""
    goal: str = ""
    items: list[PlanItem] = field(default_factory=list)
    notes: str = ""
    updated_at: str = ""
    raw_markdown: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "weekOf": self.week_of,
            "goal": self.goal,
            "items": [item.to_dict() for item in self.items],
            "notes": self.notes,
            "updatedAt": self.updated_at,
            "rawMarkdown": self.raw_markdown,
        }


@dataclass
class NoteEntry:
    """单条长期手记（对应 notes/{slug}.md 或 retired/{slug}.md）。"""

    slug: str
    note_type: str
    title: str
    hook: str
    body: str
    why: str = ""
    how_to_apply: str = ""
    created: str = ""
    modified: str = ""
    expires: str | None = None
    pinned: bool = False
    status: str = "active"  # active | retired
    used_count: int = 0
    last_used_at: str | None = None
    score: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "slug": self.slug,
            "type": self.note_type,
            "title": self.title,
            "hook": self.hook,
            "body": self.body,
            "why": self.why,
            "howToApply": self.how_to_apply,
            "created": self.created,
            "modified": self.modified,
            "expires": self.expires,
            "pinned": self.pinned,
            "status": self.status,
            "usedCount": self.used_count,
            "lastUsedAt": self.last_used_at,
            "score": round(self.score, 3),
        }
