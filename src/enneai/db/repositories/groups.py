from .abc import RepositoryABC
from ..models import Group


class GroupRepository(RepositoryABC[Group]):
    model = Group
