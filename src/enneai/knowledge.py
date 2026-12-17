from dataclasses import dataclass

from enneai.db.repositories import PersonalTypologyRepository


_personal_rep = PersonalTypologyRepository()


@dataclass(slots=True)
class UserKnowledge:
    context_override: str | None
    rag_category: str | None
    rag_enabled: bool
    label: str
    personal: bool


async def resolve_user_knowledge(user) -> UserKnowledge:
    typology_id = getattr(user.settings, "personal_typology_id", None)
    if typology_id:
        personal = await _personal_rep.get_any(typology_id)
        if personal is not None and (personal.owner_id == user.tg_id or personal.is_public):
            if personal.mode == "rag":
                return UserKnowledge(
                    context_override="",
                    rag_category=personal.category,
                    rag_enabled=True,
                    label=personal.name,
                    personal=True,
                )
            return UserKnowledge(
                context_override=personal.text,
                rag_category=None,
                rag_enabled=False,
                label=personal.name,
                personal=True,
            )
    return UserKnowledge(
        context_override=None,
        rag_category=user.settings.system,
        rag_enabled=True,
        label=user.settings.system,
        personal=False,
    )
