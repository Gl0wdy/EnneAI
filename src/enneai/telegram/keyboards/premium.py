from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from enneai.premium import PREMIUM_PLANS
from enneai.telegram.utils.custom_emoji import EMOJI_IDS


def build_premium_keyboard(*, is_admin: bool = False):
    builder = InlineKeyboardBuilder()
    for code, plan in PREMIUM_PLANS.items():
        price = f"{plan['stars']} звёзд"
        if plan["stars"] < plan["old_stars"]:
            price += f" (вместо {plan['old_stars']})"
        builder.button(
            text=f"{plan['title']} — {price}",
            callback_data=f"premium:buy:{code}",
            icon_custom_emoji_id=EMOJI_IDS["star"],
        )
    if is_admin:
        builder.button(
            text="Тестовый инвойс (без списания звёзд)",
            callback_data="premium:test_menu",
            icon_custom_emoji_id=EMOJI_IDS["info"],
        )
    builder.adjust(1)
    return builder.as_markup()


def build_test_menu_keyboard():
    builder = InlineKeyboardBuilder()
    for code, plan in PREMIUM_PLANS.items():
        builder.button(
            text=f"Тест: {plan['title']} — {plan['stars']} звёзд",
            callback_data=f"premium:test:{code}",
            icon_custom_emoji_id=EMOJI_IDS["star"],
        )
    builder.row(
        InlineKeyboardButton(
            text="Назад",
            callback_data="premium:menu",
            icon_custom_emoji_id=EMOJI_IDS["back"],
        )
    )
    return builder.as_markup()


def build_test_invoice_keyboard(plan_code: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(
                text="Оплатить тестом (0 звёзд)",
                callback_data=f"premium:test_confirm:{plan_code}",
                icon_custom_emoji_id=EMOJI_IDS["done"],
            )],
            [InlineKeyboardButton(
                text="Отмена",
                callback_data="premium:test_menu",
                icon_custom_emoji_id=EMOJI_IDS["no"],
            )],
        ]
    )


def build_back_to_premium_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(
            text="Назад",
            callback_data="premium:menu",
            icon_custom_emoji_id=EMOJI_IDS["back"],
        )]]
    )
