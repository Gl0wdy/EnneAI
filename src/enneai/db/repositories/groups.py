from .abc import RepositoryABC
from ..models import Group


class GroupRepository(RepositoryABC[Group]):
    model = Group

    async def get_or_create(self, group_id: int, name: str) -> Group:
        group = await self.model.get(group_id)
        if group is None:
            group = self.model(id=group_id, name=name or str(group_id))
            await group.save()
        elif name and group.name != name:
            group.name = name
            await group.save()
        return group
