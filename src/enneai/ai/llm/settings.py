from enneai.config import OPENROUTER_PRIMARY_MODEL, OPENROUTER_SECONDARY_MODEL
from enneai.db.repositories import GlobalSettingsRepository


_primary_model = OPENROUTER_PRIMARY_MODEL
_secondary_model = OPENROUTER_SECONDARY_MODEL

_settings_rep = GlobalSettingsRepository()


def get_primary_model() -> str:
    return _primary_model


def get_secondary_model() -> str:
    return _secondary_model


async def load_model_settings() -> None:
    global _primary_model, _secondary_model
    settings = await _settings_rep.get_current()
    _primary_model = settings.primary_model or OPENROUTER_PRIMARY_MODEL
    _secondary_model = settings.secondary_model or OPENROUTER_SECONDARY_MODEL


async def update_model_settings(
    *,
    primary_model: str | None = None,
    secondary_model: str | None = None,
) -> None:
    global _primary_model, _secondary_model
    settings = await _settings_rep.get_current()
    if primary_model is not None:
        settings.primary_model = primary_model
        _primary_model = primary_model
    if secondary_model is not None:
        settings.secondary_model = secondary_model
        _secondary_model = secondary_model
    await settings.save()
