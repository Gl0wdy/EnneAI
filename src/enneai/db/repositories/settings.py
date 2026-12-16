from .abc import RepositoryABC
from ..models import GlobalSettings


class GlobalSettingsRepository(RepositoryABC[GlobalSettings]):
    model = GlobalSettings

    async def get_current(self) -> GlobalSettings:
        settings = await self.model.get("global")
        if settings is None:
            settings = self.model()
            await settings.save()
        return settings
