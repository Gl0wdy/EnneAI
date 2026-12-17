from datetime import datetime, date, timedelta, timezone
from uuid import uuid4
from zoneinfo import ZoneInfo
from typing import Literal

from beanie import Document, Link
from pydantic import BaseModel, Field

from enneai.config import OPENROUTER_PRIMARY_MODEL, OPENROUTER_SECONDARY_MODEL


SYSTEMS = Literal["ennea", "socio", "psychosophy", "jungian", "auto"]


def quota_date() -> date:
    return (datetime.now(ZoneInfo("Europe/Moscow")) - timedelta(hours=3)).date()


class UserSettings(BaseModel):
    mode: Literal['naranjo', 'jung'] = "naranjo"
    reasoning: Literal['low', 'medium', 'high'] = "medium"
    model: str = ""
    system: SYSTEMS = "ennea"
    instructions: str = ""
    requery: bool = True
    personal_typology_id: str | None = None


class UserMessage(Document):
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    user_id: int
    user_query: str
    response: str
    rag_context: str
    system: SYSTEMS

    class Settings:
        name = "user_messages"


class User(Document):
    tg_id: int     # telegram id actually
    new: bool = True
    registered: bool = True
    is_admin: bool = False
    premium_until: datetime | None = None
    premium_plan: str = ""
    premium_charge_id: str = ""
    username: str
    settings: UserSettings = Field(default_factory=UserSettings)
    typologies: str = ''
    request_limit: int = 15
    request_remain: int = 15
    questionnaire_limit: int = 3
    questionnaire_remain: int = 3
    burmaldate: date = Field(
        default_factory=quota_date
    )
    encrypted_key: str = ""

    class Settings:
        name = "users"

    def __str__(self):
        return f'ID: {self.tg_id}\nUsername: {self.username}\nTypologies: {self.typologies}'


class Group(Document):
    id: int
    name: str
    bot_aliases: list[str] = Field(default_factory=list)
    floodwait: int = 15
    reasoning: Literal['low', 'medium', 'high'] = "medium"
    system: SYSTEMS = "ennea"
    last_request: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "groups"


class GroupMessage(UserMessage):
    group: Link[Group]
    reply_message_id: int = 0

    class Settings:
        name = "group_messages"


class AdminStatsSnapshot(Document):
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    users_count: int
    active_users: int
    messages_count: int
    requests_left: int

    class Settings:
        name = "admin_stats_snapshots"


class GlobalSettings(Document):
    id: str = "global"
    primary_model: str = OPENROUTER_PRIMARY_MODEL
    secondary_model: str = OPENROUTER_SECONDARY_MODEL

    class Settings:
        name = "global_settings"


class PersonalTypology(Document):
    id: str = Field(default_factory=lambda: uuid4().hex)
    owner_id: int
    name: str
    description: str = ""
    mode: Literal["rag", "context"] = "context"
    is_public: bool = False
    text: str = ""
    file_texts: dict[str, str] = Field(default_factory=dict)
    files: list[str] = Field(default_factory=list)
    category: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "personal_typologies"


class PremiumPayment(Document):
    id: str = Field(default_factory=lambda: uuid4().hex)
    user_id: int
    plan: str
    stars: int
    charge_id: str
    is_test: bool = False
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    class Settings:
        name = "premium_payments"
