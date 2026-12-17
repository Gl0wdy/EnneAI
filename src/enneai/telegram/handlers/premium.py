from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, and_f, or_f
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, LabeledPrice, Message, PreCheckoutQuery

from enneai.db.repositories import PremiumPaymentRepository
from enneai.premium import (
    PREMIUM_PLANS,
    format_until,
    grant_premium,
    is_premium_active,
    sync_user_limits,
)
from enneai.telegram.keyboards import premium as premium_kb
from enneai.permissions import is_bot_admin
from enneai.telegram.utils.custom_emoji import html_with_emoji
from enneai.utils.logger import logger


premium_router = Router(name="premium")
_payment_rep = PremiumPaymentRepository()


async def answer_html(target: Message, text: str, **kwargs):
    return await target.answer(html_with_emoji(text), parse_mode="HTML", **kwargs)


async def edit_html(target: Message, text: str, **kwargs):
    await target.edit_text(html_with_emoji(text), parse_mode="HTML", **kwargs)



def premium_text(user) -> str:
    active = is_premium_active(user)
    status = f"✅ Активна до *{format_until(user)}*" if active else "❌ Не активна"
    limits = (
        f"Текущие лимиты: *{user.request_limit}* запросов и "
        f"*{user.questionnaire_limit}* опросников в день."
    )
    plans_lines = []
    for plan in PREMIUM_PLANS.values():
        if plan["stars"] < plan["old_stars"]:
            price = f"*{plan['stars']} ⭐* (вместо {plan['old_stars']})"
        else:
            price = f"*{plan['stars']} ⭐*"
        plans_lines.append(f"• {plan['title']} — {price}")

    return (
        "⭐ *EnneAI Premium*\n\n"
        f"Статус: {status}\n"
        f"{limits}\n\n"
        "Что даёт Premium:\n"
        "• *100* запросов в день вместо 15;\n"
        "• *10* опросников в день вместо 3;\n"
        "• контекст диалога *50* сообщений вместо 25;\n"
        "• углублённый RAG-разбор опросников (больше источников и контекста);\n"
        "• доступ к Premium-функциям сразу после оплаты.\n\n"
        "Тарифы (разовая оплата, без автосписания):\n"
        + "\n".join(plans_lines)
        + "\n\nОплата проходит в Telegram Stars. Вернуть звёзды за неиспользованный "
        "период можно через /paysupport."
    )


async def send_premium_menu(target, user, *, edit: bool = False):
    keyboard = premium_kb.build_premium_keyboard(is_admin=await is_bot_admin(user.tg_id))
    text = premium_text(user)
    if edit and isinstance(target, Message):
        await edit_html(target, text, reply_markup=keyboard)
    else:
        await answer_html(target, text, reply_markup=keyboard)


@premium_router.message(and_f(or_f(Command("premium"), F.text == "Premium", F.text == "⭐ Premium"), F.chat.type == ChatType.PRIVATE))
async def premium_handler(message: Message, user):
    if sync_user_limits(user):
        await user.save()
    await send_premium_menu(message, user)


@premium_router.callback_query(F.data == "premium:menu")
async def premium_menu_callback(callback: CallbackQuery, user):
    if callback.message is None or not isinstance(callback.message, Message):
        await callback.answer()
        return
    if sync_user_limits(user):
        await user.save()
    await send_premium_menu(callback.message, user, edit=True)
    await callback.answer()


@premium_router.callback_query(F.data.startswith("premium:buy:"))
async def premium_buy_callback(callback: CallbackQuery, user, bot: Bot):
    plan_code = callback.data.split(":")[2]
    plan = PREMIUM_PLANS.get(plan_code)
    if plan is None:
        await callback.answer("Неизвестный тариф.", show_alert=True)
        return
    payload = f"premium:{plan_code}:{user.tg_id}:{uuid4().hex[:12]}"
    title = f"EnneAI Premium — {plan['title']}"
    description = (
        f"Premium на {plan['title']}: 100 запросов/день, 10 опросников/день, "
        "длинный контекст и глубокий RAG."
    )
    await callback.bot.send_invoice(
        chat_id=user.tg_id,
        title=title[:32],
        description=description[:255],
        payload=payload,
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice(label=title[:32], amount=plan["stars"])],
    )
    await callback.answer("Счёт на оплату отправлен")


@premium_router.pre_checkout_query()
async def pre_checkout_handler(pre_checkout_query: PreCheckoutQuery, bot: Bot):
    payload = pre_checkout_query.invoice_payload or ""
    parts = payload.split(":")
    if len(parts) >= 3 and parts[0] == "premium" and parts[1] in PREMIUM_PLANS:
        await bot.answer_pre_checkout_query(pre_checkout_query.id, ok=True)
    else:
        await bot.answer_pre_checkout_query(
            pre_checkout_query.id,
            ok=False,
            error_message="Неизвестный тариф Premium.",
        )


@premium_router.message(F.successful_payment)
async def successful_payment_handler(message: Message, user):
    payment = message.successful_payment
    if payment is None:
        return
    payload = payment.invoice_payload or ""
    parts = payload.split(":")
    if len(parts) < 3 or parts[0] != "premium" or parts[1] not in PREMIUM_PLANS:
        return
    plan_code = parts[1]
    if int(parts[2]) != user.tg_id:
        logger.warning("Premium payment payload user mismatch: {}", payload)
        return
    existing = await _payment_rep.get_by_charge_id(payment.telegram_payment_charge_id)
    if existing is not None:
        return
    await grant_premium(
        user,
        plan_code,
        stars=payment.total_amount,
        charge_id=payment.telegram_payment_charge_id,
        is_test=False,
    )
    plan = PREMIUM_PLANS[plan_code]
    await answer_html(message, 
        f"✅ *Premium активирован!*\n\n"
        f"Тариф: *{plan['title']}* ({plan['stars']} ⭐)\n"
        f"Действует до: *{format_until(user)}*\n\n"
        "Спасибо за поддержку EnneAI!"
    )


@premium_router.message(F.refunded_payment)
async def refunded_payment_handler(message: Message, user):
    refund = message.refunded_payment
    if refund is None:
        return
    payment = await _payment_rep.get_by_charge_id(refund.telegram_payment_charge_id)
    if payment is None or payment.is_test:
        return
    user.premium_until = None
    user.premium_plan = ""
    user.premium_charge_id = ""
    sync_user_limits(user)
    await user.save()
    await answer_html(message, "Возврат Stars обработан. Premium отключён.")


@premium_router.callback_query(F.data == "premium:test_menu")
async def premium_test_menu_callback(callback: CallbackQuery, user):
    if not await is_bot_admin(user.tg_id):
        await callback.answer("Только для администраторов.", show_alert=True)
        return
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            "🧪 *Тестовые инвойсы*\n\n"
            "Выберите тариф. Реальные Telegram Stars не списываются — "
            "подписка активируется в тестовом режиме.",
            reply_markup=premium_kb.build_test_menu_keyboard(),
        )
    await callback.answer()


@premium_router.callback_query(F.data.startswith("premium:test:"))
async def premium_test_invoice_callback(callback: CallbackQuery, user):
    if not await is_bot_admin(user.tg_id):
        await callback.answer("Только для администраторов.", show_alert=True)
        return
    plan_code = callback.data.split(":")[2]
    plan = PREMIUM_PLANS.get(plan_code)
    if plan is None:
        await callback.answer("Неизвестный тариф.", show_alert=True)
        return
    old_price = (
        f"вместо {plan['old_stars']} ⭐"
        if plan["stars"] < plan["old_stars"]
        else "без скидки"
    )
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            "🧾 *ТЕСТОВЫЙ ИНВОЙС* (реальные звёзды не списываются)\n\n"
            f"Товар: *EnneAI Premium — {plan['title']}*\n"
            f"Цена: *{plan['stars']} ⭐* ({old_price})\n"
            f"Покупатель: `{user.username}` (id `{user.tg_id}`)\n\n"
            "После подтверждения Premium будет выдан на этот срок в тестовом режиме.",
            reply_markup=premium_kb.build_test_invoice_keyboard(plan_code),
        )
    await callback.answer()


@premium_router.callback_query(F.data.startswith("premium:test_confirm:"))
async def premium_test_confirm_callback(callback: CallbackQuery, user):
    if not await is_bot_admin(user.tg_id):
        await callback.answer("Только для администраторов.", show_alert=True)
        return
    plan_code = callback.data.split(":")[2]
    plan = PREMIUM_PLANS.get(plan_code)
    if plan is None:
        await callback.answer("Неизвестный тариф.", show_alert=True)
        return
    charge_id = f"test:{user.tg_id}:{uuid4().hex}"
    await grant_premium(
        user,
        plan_code,
        stars=0,
        charge_id=charge_id,
        is_test=True,
    )
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            "✅ *Тестовая подписка активирована*\n\n"
            f"Тариф: *{plan['title']}*\n"
            f"Действует до: *{format_until(user)}*\n"
            "Реальные Telegram Stars не списаны.",
        )
    await callback.answer("Тестовая подписка активирована")


@premium_router.message(Command("paysupport"))
async def paysupport_handler(message: Message):
    await answer_html(message, 
        "По вопросам оплаты, возврата Stars и работы Premium напишите администратору "
        "бота или в поддержку. Опишите проблему и, если есть, приложите дату платежа."
    )


@premium_router.message(Command("terms"))
async def terms_handler(message: Message):
    await answer_html(message, 
        "*Условия Premium EnneAI*\n\n"
        "• Premium — цифровая подписка внутри Telegram-бота, оплачивается в Telegram Stars.\n"
        "• Оплата разовая: доступ открывается на выбранный срок (1, 3, 6 или 12 месяцев) без автосписания.\n"
        "• После оплаты открываются повышенные лимиты и Premium-функции.\n"
        "• Возврат Stars за неиспользованный период — через /paysupport.\n"
        "• Злоупотребление сервисом или нарушение правил Telegram может привести к отзыву доступа без возврата."
    )
