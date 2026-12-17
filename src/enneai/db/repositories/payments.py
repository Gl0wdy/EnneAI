from .abc import RepositoryABC
from ..models import PremiumPayment


class PremiumPaymentRepository(RepositoryABC[PremiumPayment]):
    model = PremiumPayment

    async def get_by_charge_id(self, charge_id: str) -> PremiumPayment | None:
        return await self.model.find_one(self.model.charge_id == charge_id)
