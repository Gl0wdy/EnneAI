import calendar
from datetime import datetime, timezone

from enneai.db.models import PremiumPayment
from enneai.db.repositories import PremiumPaymentRepository


PREMIUM_REQUEST_LIMIT = 100
PREMIUM_QUESTIONNAIRE_LIMIT = 10
FREE_REQUEST_LIMIT = 15
FREE_QUESTIONNAIRE_LIMIT = 3
BYOK_REQUEST_LIMIT = 40

PREMIUM_PLANS = {
    "1m": {
        "title": "1 месяц",
        "months": 1,
        "stars": 70,
        "old_stars": 70,
    },
    "3m": {
        "title": "3 месяца",
        "months": 3,
        "stars": 180,
        "old_stars": 210,
    },
    "6m": {
        "title": "6 месяцев",
        "months": 6,
        "stars": 330,
        "old_stars": 420,
    },
    "12m": {
        "title": "1 год",
        "months": 12,
        "stars": 600,
        "old_stars": 840,
    },
}

_payment_rep = PremiumPaymentRepository()


def ensure_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def is_premium_active(user) -> bool:
    until = ensure_utc(getattr(user, "premium_until", None))
    return bool(until and until > datetime.now(timezone.utc))


def add_months(source: datetime, months: int) -> datetime:
    month_index = source.month - 1 + months
    year = source.year + month_index // 12
    month = month_index % 12 + 1
    day = min(source.day, calendar.monthrange(year, month)[1])
    return source.replace(year=year, month=month, day=day)


def effective_limits(user) -> tuple[int, int]:
    if is_premium_active(user):
        return PREMIUM_REQUEST_LIMIT, PREMIUM_QUESTIONNAIRE_LIMIT
    if getattr(user, "encrypted_key", ""):
        return BYOK_REQUEST_LIMIT, FREE_QUESTIONNAIRE_LIMIT
    return FREE_REQUEST_LIMIT, FREE_QUESTIONNAIRE_LIMIT


def sync_user_limits(user, *, grant_fresh: bool = False) -> bool:
    request_limit, questionnaire_limit = effective_limits(user)
    changed = (
        user.request_limit != request_limit
        or user.questionnaire_limit != questionnaire_limit
    )
    user.request_limit = request_limit
    user.questionnaire_limit = questionnaire_limit
    if grant_fresh:
        changed = changed or (
            user.request_remain != request_limit
            or user.questionnaire_remain != questionnaire_limit
        )
        user.request_remain = request_limit
        user.questionnaire_remain = questionnaire_limit
    else:
        if user.request_remain > request_limit:
            user.request_remain = request_limit
            changed = True
        if user.questionnaire_remain > questionnaire_limit:
            user.questionnaire_remain = questionnaire_limit
            changed = True
    return changed


def format_until(user) -> str:
    until = ensure_utc(getattr(user, "premium_until", None))
    if not until:
        return "—"
    from zoneinfo import ZoneInfo

    return until.astimezone(ZoneInfo("Europe/Moscow")).strftime("%d.%m.%Y %H:%M МСК")


async def grant_premium(
    user,
    plan_code: str,
    *,
    stars: int,
    charge_id: str,
    is_test: bool = False,
    months: int | None = None,
) -> PremiumPayment:
    plan = PREMIUM_PLANS.get(plan_code)
    month_count = months if months is not None else plan["months"]
    now = datetime.now(timezone.utc)
    until = ensure_utc(user.premium_until)
    base = until if until and until > now else now
    user.premium_until = add_months(base, month_count)
    user.premium_plan = plan_code
    user.premium_charge_id = charge_id
    sync_user_limits(user, grant_fresh=True)
    await user.save()
    payment = PremiumPayment(
        user_id=user.tg_id,
        plan=plan_code,
        stars=stars,
        charge_id=charge_id,
        is_test=is_test,
    )
    await payment.insert()
    return payment
