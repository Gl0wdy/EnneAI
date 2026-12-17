from .abc import RepositoryABC
from ..models import PersonalTypology


class PersonalTypologyRepository(RepositoryABC[PersonalTypology]):
    model = PersonalTypology

    async def list_by_owner(self, owner_id: int) -> list[PersonalTypology]:
        return await self.model.find(self.model.owner_id == owner_id).sort(-self.model.created_at).to_list()

    async def get_owned(self, typology_id: str, owner_id: int) -> PersonalTypology | None:
        return await self.model.find_one(
            self.model.id == typology_id,
            self.model.owner_id == owner_id,
        )

    async def get_any(self, typology_id: str) -> PersonalTypology | None:
        return await self.model.get(typology_id)

    async def list_public(self) -> list[PersonalTypology]:
        return await (
            self.model.find(self.model.is_public == True)
            .sort(-self.model.created_at)
            .to_list()
        )

    async def list_selectable(self, user_id: int) -> list[PersonalTypology]:
        owned = await self.list_by_owner(user_id)
        public = await self.list_public()
        seen = set()
        result = []
        for typology in [*owned, *public]:
            if typology.id in seen:
                continue
            seen.add(typology.id)
            result.append(typology)
        return result
