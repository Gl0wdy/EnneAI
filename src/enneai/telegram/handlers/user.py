import asyncio
from datetime import datetime as dt, timezone
from io import BytesIO
from pathlib import Path

from aiogram import Router, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InputRichMessage,
    ReplyKeyboardRemove,
    ChatMemberUpdated,
)
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart, or_f, and_f
from aiogram.fsm.context import FSMContext
from aiogram.utils.formatting import (
    Text,
    Bold,
    Italic
)

from enneai.db import User
from enneai.db.models import quota_date
from enneai.ai.rag import RagContext
from enneai.knowledge import resolve_user_knowledge
from enneai.premium import format_until, is_premium_active, sync_user_limits
from enneai.permissions import is_bot_admin, is_privileged_user
from enneai.db.repositories import (
    UserMessageRepository,
    UserRepository,
    UserMessage,
    GroupMessageRepository,
    GroupMessage,
    GroupRepository,
    PersonalTypologyRepository,
)
from enneai.ai.modules.naranjo.response import Naranjo
from enneai.ai.modules.jung.response import Jung
from enneai.ai.modules.questionnaire.response import (
    DIRECT_QUESTIONNAIRE_LIMIT,
    _result_content,
    condense_questionnaire,
    hypothesize_questionnaire,
    questionnaire as questionnaire_model,
    retrieve_questionnaire_context,
)
from enneai.ai.llm.keys_rotation import KeyRotator
from enneai.ai.llm.settings import get_primary_model

import enneai.telegram.fsm as fsm
import enneai.telegram.keyboards.user as user_kb
import enneai.telegram.keyboards.group as group_kb
from enneai.telegram.utils.custom_emoji import CustomEmojis
from enneai.telegram.utils.custom_emoji import html_with_emoji
from enneai.utils.openrouter_models import fetch_free_models, format_context_length
from ..stream import TelegramStream

from enneai.config import OPENROUTER_API_KEY, ENCRYPTION_KEY, TELEGRAM_ADMIN_ID
from enneai.utils.openrouter import check_openrouter_key
from enneai.utils.encryption import Encryptor
from enneai.utils.lang import is_not_english
from enneai.scraper import scraper
from enneai.utils.logger import logger
from enneai.utils.questionnaire import (
    MAX_DOCUMENT_BYTES,
    SUPPORTED_DOCUMENT_EXTENSIONS,
    extract_questionnaire_text,
    find_google_docs_url,
    read_google_docs_questionnaire,
)


if not OPENROUTER_API_KEY:
    raise ValueError("OPENROUTER_API_KEY is not set in the environment variables.")

naranjo = Naranjo()
jung = Jung()
router = Router(name='user')
message_rep = UserMessageRepository()
group_rep = GroupMessageRepository()
group_repo = GroupRepository()
personal_rep = PersonalTypologyRepository()
user_rep = UserRepository()
encryptor = Encryptor(ENCRYPTION_KEY)
active_requests: set[int] = set()


def has_google_docs_link(message: Message) -> bool:
    return find_google_docs_url(message.text) is not None


GROUP_HISTORY_LIMIT = 100
MODEL_PAGE_SIZE = 6


async def refresh_quota(user: User) -> None:
    changed = sync_user_limits(user)
    current_quota_date = quota_date()
    if user.burmaldate != current_quota_date:
        user.request_remain = user.request_limit
        user.questionnaire_remain = user.questionnaire_limit
        user.burmaldate = current_quota_date
        changed = True
    if changed:
        await user.save()


async def get_personal_typologies(user: User):
    return await personal_rep.list_selectable(user.tg_id)


async def is_group_admin(bot, chat_id: int, user_id: int) -> bool:
    if await is_bot_admin(user_id):
        return True
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except Exception:
        return False
    status = getattr(member.status, 'value', member.status)
    return str(status) in ('administrator', 'creator')


def build_group_settings_message(group) -> dict:
    return Text(
        CustomEmojis.settings,
        Bold(f' Настройки группы «{group.name}»:\n'),
        f'$ Типология > {group.system}\n',
        f'- Уровень рассуждения > {group.reasoning}\n',
        f'- Флудвейт > {group.floodwait} сек\n',
        f'- Контекст > последние {GROUP_HISTORY_LIMIT} сообщений'
    ).as_kwargs()


@router.message(CommandStart())
async def start_handler(message: Message):    
    text = (
        "Привет! Я - типологический AI-бот **Клаудио Наранхо**"
        " [с полностью открытым исходным кодом](https://github.com/Gl0wdy/EnneAI).\n"
        "Проект выступает как экспериментально-развлекательный, но также выполняет и свою *образовательную роль.*\n"
        "# Как это работает?\n"
        "Проект основан на технологии [RAG](https://en.wikipedia.org/wiki/Retrieval-augmented_generation)"
        ", что позволяет обогащать LLM знаниями *без прямого обучения модели*. "
        "Мы используем книги от самого Наранхо, Юнга и прочих авторов в качестве источников информации.\n"
        "# Что я умею?\n"
        "Бот основан на своих предшественниках, которые некогда существовали раздельно - **бот Наранхо и бот Юнг.**\n"
        "Модуль *Наранхо* общается с пользователям в формате диалога, помогает быстро искать информацию из книг"
        " и интерпретировать её с помощью LLM, например, типируя его по ответам на вопросы.\n"
        "Модуль *Юнга* существует только и только для того, чтобы типировать различного рода fictionю." 
        " (персонажи из сериалов, книг, музыку и прочий контент). Эти два модуля **не взаимозаменяемы** и в их основе лежит абсолютно разный подход.\n\n"
        "Также можешь прислать *опросник* файлом (PDF, DOCX, TXT, MD) или ссылкой на Google Docs — я разберу его и попробую тебя типировать.\n\n"
        "Просто напиши мне свой вопрос!"
    )

    await message.answer_rich(
        InputRichMessage(markdown=text),
        reply_markup=user_kb.main_menu_keyboard
    )


# ========== ХЭНДЛЕР ОЧЕРЕДИ (!!!) ================
@router.message(Command('cancel'))
async def command_cancel_handler(message: Message, state: FSMContext):
    await state.clear()
    await message.answer('Запрос отменен.')

@router.message(fsm.ProfileStates.in_progress)
async def in_progress_handler(message: Message):
    content = Text(CustomEmojis.pepe_thinking, " Ваш запрос обрабатывается. Пожалуйста, подождите...")
    await message.answer(
        **content.as_kwargs())


# =========== ХЭНДЛЕРЫ КОМАНД ================
@router.message(Command('clear'))
async def command_clear_handler(message: Message, state: FSMContext):
    content = Text(
        CustomEmojis.clear,
        ' Это полностью сотрёт боту память о вашей последней переписке. Вы уверены?'
    )
    
    await message.answer(
        **content.as_kwargs(),
        reply_markup=user_kb.build_reply_keyboard('Стереть', 'Отмена')
    )
    await state.set_state(fsm.CommandStates.waiting_for_clear)

@router.message(fsm.CommandStates.waiting_for_clear)
async def clear_confirmation_handler(message: Message, state: FSMContext):
    match message.text:
        case 'Стереть':
            await message_rep.clear_history(message.from_user.id)
            await message.answer(
                'Теперь вы начинаете с чистого листа...',
                reply_markup=user_kb.main_menu_keyboard
            )
            await state.clear()
        case 'Отмена':
            await message.answer(
                'Очистка истории отменена. Продолжайте.',
                reply_markup=user_kb.main_menu_keyboard
            )
            await state.clear()
        case _:
            await message.answer('Просто нажми на кнопку. Не нужно ничего писать.')

@router.message(
    or_f(
        Command('profile'),
        F.text == 'Профиль'
    )
)
async def show_profile_handler(message: Message, user: User):
    await refresh_quota(user)
    args = [
        CustomEmojis.account,
        " Это вы, ",
        Bold(user.username),
        ":\n",
        Italic('> ' + user.typologies),
        "\n",
        "> осталось ",
        Italic(f"{user.request_remain}/{user.request_limit}"),
        " запросов и ",
        Italic(f"{user.questionnaire_remain}/{user.questionnaire_limit}"),
        " опросников на сегодня.",
    ]
    if is_premium_active(user):
        args.extend(["\n", CustomEmojis.star, f" Premium до {format_until(user)}"])
    content = Text(*args)

    await message.answer(**content.as_kwargs())

def build_settings_message(user: User, personal_typologies=()):
    knowledge_label = user_kb.knowledge_label(user, personal_typologies)
    args = [
        CustomEmojis.settings,
        Bold(' Настройки:\n'),
        f'$ Режим > {user.settings.mode}\n',
        f'- Уровень рассуждения > {user.settings.reasoning}\n',
        f'- База знаний > {knowledge_label}\n',
        '- Re-query > ',
    ]
    if user.settings.requery:
        args.extend([CustomEmojis.yes, ' ON\n'])
    else:
        args.extend([CustomEmojis.no, ' OFF\n'])
    args.append(f'$ LLM Модель > {user.settings.model or get_primary_model()}\n')
    return Text(*args).as_kwargs()

async def _show_model_menu(target: Message, user: User, page: int = 0, *, edit: bool = False, notice: str = ""):
    try:
        models = await fetch_free_models()
    except Exception as exc:
        logger.warning("Failed to fetch OpenRouter free models: {}", exc)
        text = (
            "⚠️ *Не удалось загрузить список бесплатных моделей OpenRouter.*\n\n"
            "Можно ввести ID модели вручную или попробовать позже."
        )
        if edit:
            await target.edit_text(
                html_with_emoji(text),
                parse_mode="HTML",
                reply_markup=user_kb.build_model_menu_keyboard([], 0, 1, bool(user.settings.model)),
            )
        else:
            await target.answer(
                html_with_emoji(text),
                parse_mode="HTML",
                reply_markup=user_kb.build_model_menu_keyboard([], 0, 1, bool(user.settings.model)),
            )
        return

    total_pages = max(1, (len(models) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = models[page * MODEL_PAGE_SIZE:(page + 1) * MODEL_PAGE_SIZE]
    current_model = user.settings.model or get_primary_model()
    suffix = "" if user.settings.model else " (глобальная по умолчанию)"
    lines = [
        "🤖 *Выбор LLM-модели*",
        "",
        f"Текущая модель: `{current_model}`{suffix}",
        "",
        "⚠️ *Внимание!* Меняйте LLM-модель только если понимаете, что делаете. "
        "Неподходящая модель может отвечать хуже, не поддерживать нужные функции или быть недоступной. "
        "Сбросить свой выбор можно кнопкой «Сбросить на модель по умолчанию».",
        "",
    ]
    if notice:
        lines.extend([f"✅ {notice}", ""])
    if models:
        lines.append(
            f"Бесплатные модели OpenRouter ({len(models)}). "
            "Нажмите на название, чтобы посмотреть характеристики:"
        )
    else:
        lines.append("Сейчас OpenRouter не вернул бесплатных текстовых моделей.")
    text = "\n".join(lines)
    keyboard = user_kb.build_model_menu_keyboard(
        chunk, page, total_pages, bool(user.settings.model)
    )
    if edit:
        await target.edit_text(html_with_emoji(text), parse_mode="HTML", reply_markup=keyboard)
    else:
        await target.answer(html_with_emoji(text), parse_mode="HTML", reply_markup=keyboard)


async def _show_model_detail(
    target: Message,
    user: User,
    page: int,
    index: int,
    *,
    edit: bool = False,
):
    try:
        models = await fetch_free_models()
    except Exception as exc:
        logger.warning("Failed to fetch OpenRouter free models: {}", exc)
        await target.answer("Не удалось загрузить список моделей. Попробуйте позже.")
        return
    total_pages = max(1, (len(models) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    absolute_index = page * MODEL_PAGE_SIZE + index
    if absolute_index < 0 or absolute_index >= len(models) or index >= MODEL_PAGE_SIZE:
        await target.answer("Модель не найдена. Обновите список моделей.")
        return
    model = models[absolute_index]
    architecture = model.get("architecture") or {}
    input_modalities = ", ".join(architecture.get("input_modalities") or []) or "—"
    output_modalities = ", ".join(architecture.get("output_modalities") or []) or "—"
    params = ", ".join(model.get("supported_parameters") or []) or "—"
    description = (model.get("description") or "Описание не указано.").strip()
    if len(description) > 900:
        description = description[:900].rstrip() + "…"
    is_selected = user.settings.model == model["id"]
    lines = [
        f"🤖 *{model.get('name') or model['id']}*",
        "",
        f"ID: `{model['id']}`",
        f"Контекст: *{format_context_length(model.get('context_length'))}* токенов",
        f"Модальности: {input_modalities} → {output_modalities}",
        "Цена: *бесплатно*",
        f"Поддерживаемые параметры: {params}",
        "",
        "*Описание:*",
        description,
        "",
        "⚠️ *Внимание!* Выбирайте модель только если понимаете, что делаете: "
        "некоторые модели могут хуже следовать инструкциям, не поддерживать нужные функции "
        "или быть временно недоступны.",
    ]
    keyboard = user_kb.build_model_detail_keyboard(page, index, is_selected)
    text = "\n".join(lines)
    if edit:
        await target.edit_text(html_with_emoji(text), parse_mode="HTML", reply_markup=keyboard)
    else:
        await target.answer(html_with_emoji(text), parse_mode="HTML", reply_markup=keyboard)


@router.message(
    or_f(
        Command('settings'),
        F.text == 'Настройки'
    )
)
async def show_settings_handler(message: Message, user: User):
    if message.chat.type != ChatType.PRIVATE:
        if not await is_group_admin(message.bot, message.chat.id, user.tg_id):
            await message.answer('Менять настройки группы могут только администраторы.')
            return
        group = await group_repo.get_or_create(
            message.chat.id,
            message.chat.title or str(message.chat.id),
        )
        await message.answer(
            **build_group_settings_message(group),
            reply_markup=group_kb.build_group_settings_keyboard(group),
        )
        return

    personal = await get_personal_typologies(user)
    text = build_settings_message(user, personal)
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user, personal)
    )


@router.callback_query(F.data.startswith('gsettings:'))
async def switch_group_settings_handler(callback: CallbackQuery, user: User):
    if callback.data is None or not isinstance(callback.message, Message):
        await callback.answer()
        return
    if callback.message.chat.type == ChatType.PRIVATE:
        await callback.answer()
        return
    if not await is_group_admin(callback.bot, callback.message.chat.id, user.tg_id):
        await callback.answer('Менять настройки группы могут только администраторы.', show_alert=True)
        return

    _, field, value = callback.data.split(':')
    group = await group_repo.get_or_create(
        callback.message.chat.id,
        callback.message.chat.title or str(callback.message.chat.id),
    )
    match field:
        case 'system':
            group.system = value
        case 'reasoning':
            group.reasoning = value
        case 'floodwait':
            try:
                floodwait = int(value)
            except ValueError:
                await callback.answer('Некорректное значение флудвейта.', show_alert=True)
                return
            group.floodwait = max(0, floodwait)

    await group.save()
    await callback.message.edit_text(
        **build_group_settings_message(group),
        reply_markup=group_kb.build_group_settings_keyboard(group),
    )
    await callback.answer(f'Настройка группы изменена: {field}')

@router.callback_query(F.data.startswith('settings'))
async def switch_settings_handler(callback: CallbackQuery, user: User, state: FSMContext):
    if callback.data is None or not isinstance(callback.message, Message):
        await callback.answer()
        return
    parts = callback.data.split(':', 2)
    field = parts[1]
    value = parts[2] if len(parts) > 2 else ''

    if field == 'noop':
        await callback.answer()
        return
    if field == 'menu':
        personal = await get_personal_typologies(user)
        text = build_settings_message(user, personal)
        await callback.message.edit_text(
            **text,
            reply_markup=user_kb.build_settings_keyboard(user, personal),
        )
        await callback.answer()
        return
    if field == 'model':
        await state.clear()
        await _show_model_menu(callback.message, user, 0, edit=True)
        await callback.answer()
        return
    if field == 'model_page':
        try:
            page = int(value)
        except ValueError:
            page = 0
        await state.clear()
        await _show_model_menu(callback.message, user, page, edit=True)
        await callback.answer()
        return
    if field == 'mi':
        try:
            page_raw, index_raw = value.split(':', 1)
            page, index = int(page_raw), int(index_raw)
        except ValueError:
            await callback.answer('Некорректная модель.', show_alert=True)
            return
        await state.clear()
        await _show_model_detail(callback.message, user, page, index, edit=True)
        await callback.answer()
        return
    if field == 'mp':
        try:
            page_raw, index_raw = value.split(':', 1)
            page, index = int(page_raw), int(index_raw)
        except ValueError:
            await callback.answer('Некорректная модель.', show_alert=True)
            return
        try:
            models = await fetch_free_models()
        except Exception:
            await callback.answer('Не удалось загрузить список моделей.', show_alert=True)
            return
        total_pages = max(1, (len(models) + MODEL_PAGE_SIZE - 1) // MODEL_PAGE_SIZE)
        page = max(0, min(page, total_pages - 1))
        absolute_index = page * MODEL_PAGE_SIZE + index
        if absolute_index < 0 or absolute_index >= len(models):
            await callback.answer('Модель не найдена.', show_alert=True)
            return
        model = models[absolute_index]
        user.settings.model = model['id']
        await user.save()
        await state.clear()
        await _show_model_menu(
            callback.message,
            user,
            page,
            edit=True,
            notice=f"Выбрана модель: {model.get('name') or model['id']}.",
        )
        await callback.answer('Модель выбрана')
        return
    if field == 'model_default':
        user.settings.model = ''
        await user.save()
        await state.clear()
        await _show_model_menu(
            callback.message,
            user,
            0,
            edit=True,
            notice=f"Модель сброшена на глобальную: {get_primary_model()}.",
        )
        await callback.answer('Модель сброшена на значение по умолчанию')
        return
    if field == 'model_manual':
        await callback.message.reply(
            "⚠️ *Внимание!* Вводите ID модели OpenRouter только если понимаете, что делаете.\n"
            "Пример: `nvidia/nemotron-3.5-lightning:free`.\n"
            "Отправьте ID одним сообщением. Кнопка «По умолчанию» вернёт глобальную модель.",
            reply_markup=user_kb.build_reply_keyboard('По умолчанию'),
        )
        await state.set_state(fsm.CommandStates.waiting_for_model)
        await callback.answer()
        return

    match field:
        case 'mode':
            user.settings.mode = value
        case 'reasoning':
            user.settings.reasoning = value
        case 'system':
            if value.startswith('personal:'):
                typology_id = value.split(':', 1)[1]
                personal = await get_personal_typologies(user)
                typology = next((t for t in personal if t.id == typology_id), None)
                if typology is None:
                    await callback.answer('Типология недоступна.', show_alert=True)
                    return
                user.settings.personal_typology_id = typology.id
            else:
                user.settings.system = value
                user.settings.personal_typology_id = None
        case 'requery':
            user.settings.requery = value == 'on'
        case 'instructions':
            await callback.message.reply(
                'Введите дополнительные инструкции (промпт) для LLM. Они будут использоваться при формировании ответа на ваш запрос.',
                reply_markup=user_kb.build_reply_keyboard('Без инструкций')
            )
            await state.set_state(fsm.CommandStates.waiting_for_instructions)
            await callback.answer()
            return
        case _:
            await callback.answer('Неизвестная настройка.')
            return

    await user.save()
    personal = await get_personal_typologies(user)
    text = build_settings_message(user, personal)
    await callback.message.edit_text(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user, personal)
    )

    await callback.answer(f'Вы успешно сменили {field}!')


@router.message(fsm.CommandStates.waiting_for_instructions)
async def instructions_handler(message: Message, user: User, state: FSMContext):
    if message.text == 'Без инструкций':
        user.settings.instructions = ''
    else:
        user.settings.instructions = message.text

    await user.save()
    personal = await get_personal_typologies(user)
    text = build_settings_message(user, personal)
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user, personal)
    )
    await state.clear()

@router.message(fsm.CommandStates.waiting_for_model)
async def model_handler(message: Message, user: User, state: FSMContext):
    text_value = (message.text or '').strip()
    if text_value.lower() in ('/cancel', 'отмена'):
        await state.clear()
        await message.answer('Смена модели отменена.', reply_markup=user_kb.main_menu_keyboard)
        return
    if text_value == 'По умолчанию':
        user.settings.model = ''
    else:
        if not text_value or any(ch.isspace() for ch in text_value):
            await message.answer('ID модели не должен содержать пробелы. Попробуйте ещё раз.')
            return
        user.settings.model = text_value

    await user.save()
    await state.clear()
    personal = await get_personal_typologies(user)
    text = build_settings_message(user, personal)
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user, personal)
    )


@router.message(F.text == 'По умолчанию')
async def default_model_handler(message: Message, user: User, state: FSMContext):
    user.settings.model = ''
    await user.save()
    await state.clear()
    personal = await get_personal_typologies(user)
    text = build_settings_message(user, personal)
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user, personal)
    )

@router.message(Command('key'))
async def wait_for_key_handler(message: Message, user: User, state: FSMContext):
    if user.encrypted_key:
        text = 'Вы уже зарегистрировали свой ключ. Если хотите поменять его, просто пришлите новый.'
    else:
        text = 'Зарегистрируйте свой ключ [здесь](https://openrouter.ai/workspaces/default/keys) и пришлите его ниже ("бурмалда" для отмены).'

    await state.set_state(fsm.CommandStates.waiting_for_key)
    await message.answer(text, reply_markup=user_kb.register_key_keyboard)

@router.message(fsm.CommandStates.waiting_for_key)
async def fetch_key_handler(
    message: Message,
    user: User,
    state: FSMContext,
    keychain: KeyRotator
):
    key = (message.text or '').strip()
    if key.lower() == 'бурмалда':
        await message.answer('Отменено...', reply_markup=user_kb.main_menu_keyboard)
        await state.clear()
        return

    if not key:
        await message.answer('Пришлите ключ текстом или отправьте «бурмалда» для отмены.')
        return

    msg = await message.answer('Проверяем ваш ключ...')
    try:
        is_valid = await check_openrouter_key(key)
        if is_valid:
            keychain.add_key(key)
            await msg.edit_text(
                '*Ключ успешно зарегистрирован!*\nВаши лимиты были расширены.'
            )
            user.encrypted_key = encryptor.encrypt(key)
            if is_premium_active(user):
                sync_user_limits(user, grant_fresh=True)
            else:
                user.request_remain = 40
                user.request_limit = 40
            await user.save()
        else:
            await msg.edit_text(
                '*Ключ невалиден*. Попробуйте команду /key снова и проверьте целостность своего ключа.'
            )
    except Exception as exc:
        logger.exception("Ошибка при проверке ключа пользователя {}: {}", user.tg_id, exc)
        await msg.edit_text(
            'Не удалось проверить ключ из-за временной ошибки. Попробуйте ещё раз позже.',
            reply_markup=None
        )
    finally:
        await state.clear()
    


# =========== ХЭНДЛЕРЫ ПЕРСОНАЛИЗАЦИИ ================

@router.message(
    or_f(
        Command('persona'),
        fsm.ProfileStates.waiting_for_confirmation
    )
)
async def custom_username_handler(message: Message, state: FSMContext, user: User):
    if message.text not in ('Да', '/persona'):
        await state.clear()
        # ВОТ ЭТА ХУЙНЯ УНИЧТОЖИЛА ПРОД 
        user.new = False
        user.username = message.from_user.full_name
        await user.save()

        await message.answer('Хорошо. Повторите свой запрос.', reply_markup=ReplyKeyboardRemove())
        return

    await message.answer(
        '1. Как к вам обращаться? Введите никнейм (или "бурмалда" для отмены).',
        reply_markup=user_kb.build_username_keyboard(message.from_user.full_name)
    )
    await state.set_state(fsm.ProfileStates.waiting_for_username)

@router.message(fsm.ProfileStates.waiting_for_username)
async def custom_username_handler(message: Message, user: User, state: FSMContext):
    if message.text != 'бурмалда':
        user.username = message.text
        await user.save()
    else:
        user.username = message.from_user.full_name
        await user.save()

    await message.answer(
        f'2. Славно, *{user.username}*.\nНапиши свои типологии. Если не знаешь точно, можешь написать предположительные (или "бурмалда" для отмены).',
        reply_markup=user_kb.build_reply_keyboard('Скип')
    )
    await state.set_state(fsm.ProfileStates.waiting_for_typologies)

@router.message(fsm.ProfileStates.waiting_for_typologies)
async def custom_typologies_handler(message: Message, user: User, state: FSMContext):
    if message.text != 'бурмалда':
        user.typologies = message.text
    else:
        user.typologies = 'Не указаны'
    user.new = False
    await user.save()

    await message.answer(
        'Ваши предыдущие ответы повлияют на работу бота.\nПосмотреть ваши текущие данные можно с помощью /profile. Хорошего пользования!\n_Заполнить заново - /persona_'
    )
    await state.clear()


# =========== ХЭНДЛЕРЫ ЗАПРОСОВ ================

@router.my_chat_member(or_f(F.new_chat_member.status == "member", F.new_chat_member.status == "administrator"))
async def new_chat_handler(event: ChatMemberUpdated):
    if event.chat.type != ChatType.PRIVATE:
        await group_repo.get_or_create(event.chat.id, event.chat.title or str(event.chat.id))
    await event.answer(
        (
            'Привет! Я типологический бот *Клаудио Наранхо*.\n'
            f'Я храню историю чата (последние {GROUP_HISTORY_LIMIT} сообщений, которые были написаны *после* моего добавления в группу) '
            'и на их основе могу типировать участников, проводить интерактивы и отвечать на вопросы в своём обычном режиме.\n'
            'Если вам нужна более высокая точность ответов, лучше напишите мне в ЛС. '
            'Чтобы спросить у меня что-нибудь, напиши "@typologyAIbot" и свой запрос.\n'
            'Настройки группы (типология, уровень рассуждения, флудвейт) доступны администраторам через /settings.\n'
            'Для корректной работы бота в группе рекомендуется выдать ему права администратора.'
        )
    )


async def get_chat_history(user_id: int | None = None, group_id: int | None = None):
    if user_id and group_id:
        raise RuntimeError("Either a user id or a group id is required. Cannot use both.")

    if user_id:
        chat = await message_rep.get_all(UserMessage.user_id == user_id)
    else:
        chat = await group_rep.get_history(group_id, limit=GROUP_HISTORY_LIMIT)

    chat_history = []
    user_names: dict[int, str] = {}
    for msg in chat:
        if user_id:
            chat_history.append({'role': 'user', 'content': msg.user_query})
            if msg.response:
                chat_history.append({'role': 'assistant', 'content': msg.response})
            continue

        sender_name = user_names.get(msg.user_id)
        if sender_name is None:
            sender = await user_rep.get_by_telegram_id(msg.user_id)
            sender_name = sender.username if sender else str(msg.user_id)
            user_names[msg.user_id] = sender_name

        chat_history.append(
            {
                'role': 'user',
                'content': (
                    f'META:\ndate: {msg.created_at}\nsystem: {msg.system}\n'
                    f'from user: {sender_name} (id: {msg.user_id})\n\n'
                    f'CONTENT: {msg.user_query}'
                ),
            }
        )
        if msg.response:
            chat_history.append({'role': 'assistant', 'content': msg.response})

    return chat_history


async def _process_questionnaire(
    message: Message,
    user: User,
    state: FSMContext,
    keychain: KeyRotator,
    *,
    filename: str,
    load_text,
):
    await refresh_quota(user)
    if not is_privileged_user(user) and user.questionnaire_remain <= 0:
        await message.answer(
            f'*Лимит опросников на сегодня исчерпан* ({user.questionnaire_limit}). '
            'Лимиты сбрасываются в 03:00 по МСК.'
        )
        return
    if user.tg_id in active_requests:
        await message.answer('Ваш предыдущий запрос ещё обрабатывается. Пожалуйста, подождите.')
        return

    knowledge = await resolve_user_knowledge(user)
    premium = is_premium_active(user)
    preferred_key = None
    if user.encrypted_key:
        try:
            preferred_key = encryptor.decrypt(user.encrypted_key)
        except Exception as exc:
            logger.warning("Не удалось расшифровать пользовательский ключ {}: {}", user.tg_id, exc)

    active_requests.add(user.tg_id)
    await state.set_state(fsm.ProfileStates.in_progress)
    status = await message.answer('Читаю опросник...')
    try:
        text = await load_text()
        if len(text) > DIRECT_QUESTIONNAIRE_LIMIT:
            await status.edit_text('Опросник большой, разбираю его по фрагментам...')
        content = await condense_questionnaire(text, keychain, preferred_key=preferred_key)

        await status.edit_text('Определяю предполагаемые типы...')
        _, queries = await hypothesize_questionnaire(
            content,
            keychain=keychain,
            typology=user.settings.system,
            username=user.username,
            typologies=user.typologies,
            preferred_key=preferred_key,
            context_override=knowledge.context_override,
        )

        await status.edit_text('Ищу материалы по предполагаемым типам в базе знаний...')
        if knowledge.rag_enabled:
            rag_data = await retrieve_questionnaire_context(
                queries,
                user.settings.system,
                rag_category=knowledge.rag_category,
                deep=premium,
            )
        else:
            rag_data = RagContext(text='', sources=[], chunks=[])

        await status.edit_text('Формирую итоговый разбор...')
        chunks = await keychain.rotate(
            questionnaire_model.response,
            preferred_key=preferred_key,
            model=user.settings.model,
            questionnaire=content,
            rag_data=rag_data,
            typology=user.settings.system,
            context_override=knowledge.context_override,
            username=user.username,
            typologies=user.typologies,
            stream=True,
            reasoning_effort=user.settings.reasoning,
        )
        telegram_stream = TelegramStream(message.bot, message.chat.id)
        response = await telegram_stream.stream(chunks)
        if not response:
            raise RuntimeError('Модель вернула пустой ответ.')
        try:
            await status.delete()
        except Exception:
            pass

        await message_rep.create(
            user_id=user.tg_id,
            user_query=f'[Опросник: {filename}]',
            response=response,
            rag_context=rag_data.text,
            system=user.settings.system,
        )
        if not is_privileged_user(user):
            user.questionnaire_remain = max(0, user.questionnaire_remain - 1)
    except Exception as exc:
        try:
            await status.delete()
        except Exception:
            pass
        await message.answer(
            f'Произошла ошибка при обработке опросника: {exc}',
            parse_mode=None
        )
        logger.exception("Error processing questionnaire for user {}: {}", user.tg_id, exc)
    finally:
        await state.clear()
        active_requests.discard(user.tg_id)
        await user.save()


@router.message(and_f(F.document, F.chat.type == ChatType.PRIVATE))
async def questionnaire_document_handler(
    message: Message,
    user: User,
    state: FSMContext,
    keychain: KeyRotator,
):
    document = message.document
    filename = document.file_name or 'questionnaire'
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_DOCUMENT_EXTENSIONS:
        await message.answer(
            'Неподдерживаемый формат файла. Пришли опросник в PDF, DOCX, TXT или MD.'
        )
        return
    if document.file_size and document.file_size > MAX_DOCUMENT_BYTES:
        await message.answer('Файл слишком большой. Максимальный размер — 20 МБ.')
        return

    async def load_text() -> str:
        buffer = BytesIO()
        await message.bot.download(document, destination=buffer)
        return await asyncio.to_thread(
            extract_questionnaire_text,
            filename,
            buffer.getvalue(),
        )

    await _process_questionnaire(
        message,
        user,
        state,
        keychain,
        filename=filename,
        load_text=load_text,
    )


@router.message(and_f(F.text, F.chat.type == ChatType.PRIVATE, has_google_docs_link))
async def questionnaire_google_docs_handler(
    message: Message,
    user: User,
    state: FSMContext,
    keychain: KeyRotator,
):
    async def load_text() -> str:
        return await read_google_docs_questionnaire(message.text)

    await _process_questionnaire(
        message,
        user,
        state,
        keychain,
        filename='Google Docs',
        load_text=load_text,
    )


@router.message(and_f(F.text, F.chat.type == ChatType.PRIVATE))
async def request_handler(
    message: Message, 
    user: User, 
    state: FSMContext,
    keychain: KeyRotator
):
    if user.new:
        await message.answer(
            'Желаете ли вы персонализировать бота под себя? Это займет пару секунд.',
            reply_markup=user_kb.build_reply_keyboard('Да', 'Нет')
        )
        await state.set_state(fsm.ProfileStates.waiting_for_confirmation)
        return

    await refresh_quota(user)

    preferred_key = None
    if user.encrypted_key:
        try:
            preferred_key = encryptor.decrypt(user.encrypted_key)
        except Exception as exc:
            logger.warning("Не удалось расшифровать пользовательский ключ {}: {}", user.tg_id, exc)

    request_cost = 2 if user.settings.requery else 1
    if user.request_remain < request_cost and not is_privileged_user(user):
        text = (
            f'*Недостаточно запросов на сегодня* '
            f'({user.request_remain}/{request_cost} нужно). '
            'Лимиты сбрасываются в 03:00 по МСК.'
        )
        if not user.encrypted_key:
            text += '\nЧтобы расширить лимиты, создайте свой [ключ OpenRouter](https://openrouter.ai/settings/keys) с помощью команды /key'
            await message.answer(text, reply_markup=user_kb.register_key_keyboard)
        else:
            await message.answer(text)
        return

    knowledge = await resolve_user_knowledge(user)
    premium = is_premium_active(user)
    chat_history = await get_chat_history(user.tg_id)
    history_limit = 50 if premium else 25
    chat_history = [
        {'role': 'system', 'content': f'Additional instructions from USER: {user.settings.instructions}'}
    ] + chat_history[-history_limit:]
    if user.tg_id in active_requests:
        await message.answer('Ваш предыдущий запрос ещё обрабатывается. Пожалуйста, подождите.')
        return

    active_requests.add(user.tg_id)
    await state.set_state(fsm.ProfileStates.in_progress)

    try:
        match user.settings.mode:
            case 'naranjo':
                if user.settings.requery:
                    content = Text(CustomEmojis.rika_thinking, " Наранхо переделывает ваш запрос...")
                    msg = await message.answer(
                        **content.as_kwargs()
                    )
                    rag_query = await keychain.rotate(
                        naranjo.requery,
                        preferred_key=preferred_key,
                        typology=user.settings.system,
                        query=message.text,
                        history=chat_history,
                        context_override=knowledge.context_override,
                    )
                    if rag_query == 'None':
                        await msg.edit_text('Дополнительный поиск не требуется. Формирую ответ...')
                    else:
                        await msg.edit_text(f'Уточняю информацию по запросу _"{rag_query}"_. Формирую ответ...')
                else:
                    rag_query = message.text
                
                rag_data, chunks = await keychain.rotate(
                    naranjo.response,
                    preferred_key=preferred_key,
                    model=user.settings.model,
                    rag_query=rag_query,
                    query=message.text,
                    history=chat_history,
                    typology=user.settings.system,
                    username=user.username,
                    typologies=user.typologies,
                    context_override=knowledge.context_override,
                    rag_category=knowledge.rag_category,
                    rag_enabled=knowledge.rag_enabled,
                    stream=True,
                    reasoning_effort=user.settings.reasoning
                )
            case 'jung':
                if is_not_english(message.text):
                    content = Text(CustomEmojis.warning, " Полезный совет: пиши имя нужного тебе персонажа на латинице (будет лучше индексация -> лучше и ответ)\n:3")
                    await message.answer(**content.as_kwargs())

                content = Text(CustomEmojis.rika_thinking, " Юнг углубляется в ваш piece of media...")
                msg = await message.answer(**content.as_kwargs())
                web_text = await scraper(message.text)
                await msg.edit_text('*Найдена информация по вашему запросу*. Один момент...')

                if user.settings.requery:
                    rag_query = await keychain.rotate(
                        jung.requery,
                        preferred_key=preferred_key,
                        typology=user.settings.system,
                        query=web_text,
                        history=chat_history,
                        context_override=knowledge.context_override,
                    )
                    await msg.edit_text(f'Уточняю информацию по запросу _"{rag_query}"_. Формирую ответ...')
                else:
                    content = Text(CustomEmojis.warning, ' Предупреждение: работа Юнга может значительно ухудшиться с выключенным requery.\nСменить это можно в /settings')
                    await message.answer(**content.as_kwargs())
                    rag_query = message.text
                
                rag_data, chunks = await keychain.rotate(
                    jung.response,
                    preferred_key=preferred_key,
                    model=user.settings.model,
                    web_text=web_text,
                    query=message.text,
                    history=chat_history,
                    typology=user.settings.system,
                    username=user.username,
                    typologies=user.typologies,
                    context_override=knowledge.context_override,
                    stream=True,
                    reasoning_effort=user.settings.reasoning
                )
            case _:
                await message.answer('Выберите режим работы бота с помощью /settings.')
                return
        
        telegram_stream = TelegramStream(
            message.bot, message.chat.id
        )
        response = await telegram_stream.stream(chunks)
        if not response.strip():
            raise RuntimeError('Пустой ответ не был отправлен пользователю')

        if not is_privileged_user(user):
            user.request_remain -= request_cost
        await user.save()

        await message_rep.create(
            user_id=user.tg_id,
            user_query=message.text,
            response=response,
            rag_context=rag_data.text,
            system=user.settings.system
        )

    except Exception as exc:
        error_text = (
            f'Произошла ошибка при обработке запроса: {exc}.\n'
            f'Осталось запросов на сегодня: {user.request_remain}.\n'
            f'Попробуйте ещё раз или зарегистрируйте свой личный ключ OpenRouter с помощью команды /key, чтобы расширить лимиты.'
        )
        try:
            await message.answer(
                error_text,
                reply_markup=user_kb.register_key_keyboard,
                parse_mode=None
            )
            logger.exception("Error processing request for user {}: {}", user.tg_id, exc)
        except Exception as send_exc:
            await message.answer(
                error_text,
                reply_markup=user_kb.register_key_keyboard,
                parse_mode=None
            )
            logger.exception("Error generating response for user {}: {}", user.tg_id, send_exc)
    finally:
        await state.clear()
        active_requests.discard(user.tg_id)
        await user.save()


@router.message(and_f(F.text, F.chat.type != ChatType.PRIVATE))
async def group_request_handler(
    message: Message,
    user: User,
    keychain: KeyRotator
):
    await refresh_quota(user)
    query = message.text or ''
    group = await group_repo.get_or_create(
        message.chat.id,
        message.chat.title or str(message.chat.id),
    )

    bot = await message.bot.me()
    aliases = {alias.lower() for alias in [*group.bot_aliases, bot.username] if alias}
    lowered_query = query.lower()
    mentioned = any(f'@{alias}' in lowered_query for alias in aliases)
    if (
        not mentioned
        and message.reply_to_message is not None
        and message.reply_to_message.from_user is not None
        and message.reply_to_message.from_user.id == bot.id
    ):
        mentioned = True

    if not mentioned:
        await group_rep.create(
            group=group,
            user_id=user.tg_id,
            user_query=query,
            response='',
            rag_context='',
            system=group.system,
        )
        return

    if not user.registered:
        await message.answer(
            'Чтобы обращаться ко мне в группе, сначала запусти меня в личных сообщениях.',
            reply_markup=group_kb.build_group_register_keyboard(bot.username),
        )
        return

    request_cost = 2 if user.settings.requery else 1
    if user.request_remain < request_cost and not is_privileged_user(user):
        await message.answer(
            f'*Недостаточно запросов на сегодня* '
            f'({user.request_remain}/{request_cost} нужно). '
            'Лимиты сбрасываются в 03:00 по МСК.'
        )
        return

    now = dt.now(timezone.utc)
    last_request = group.last_request
    if last_request.tzinfo is None:
        last_request = last_request.replace(tzinfo=timezone.utc)
    elapsed = (now - last_request).total_seconds()
    if elapsed < group.floodwait:
        await message.answer(
            f'Ограничение на весь чат: подождите {int(group.floodwait - elapsed)} секунд.'
        )
        return

    preferred_key = None
    if user.encrypted_key:
        try:
            preferred_key = encryptor.decrypt(user.encrypted_key)
        except Exception as exc:
            logger.warning("Не удалось расшифровать пользовательский ключ {}: {}", user.tg_id, exc)

    chat_history = await get_chat_history(group_id=message.chat.id)
    status = await message.answer('Наранхо думает над ответом...')
    try:
        if user.settings.requery:
            rag_query = await keychain.rotate(
                naranjo.requery,
                preferred_key=preferred_key,
                typology=group.system,
                query=query,
                history=chat_history
            )
            if rag_query == 'None':
                await status.edit_text('Дополнительный поиск не требуется. Формирую ответ...')
            else:
                await status.edit_text(f'Уточняю информацию по запросу _"{rag_query}"_. Формирую ответ...')
        else:
            rag_query = query

        rag_data, result = await keychain.rotate(
            naranjo.response,
            preferred_key=preferred_key,
            model=user.settings.model,
            rag_query=rag_query,
            query=query,
            history=chat_history,
            typology=group.system,
            username=user.username,
            typologies=user.typologies,
            reasoning_effort=group.reasoning
        )
        response_text = _result_content(result)

        group.last_request = now
        await group.save()
        await group_rep.create(
            group=group,
            user_id=user.tg_id,
            user_query=query,
            response=response_text,
            rag_context=rag_data.text,
            system=group.system,
        )
        if not is_privileged_user(user):
            user.request_remain -= request_cost
        await message.answer_rich(
            InputRichMessage(markdown=response_text)
        )
    except Exception as exc:
        await message.answer(
            f'Произошла ошибка при обработке запроса: {exc}.\n'
            f'Осталось запросов на сегодня: {user.request_remain}.',
            parse_mode=None
        )
        logger.exception("Error processing group request for user {}: {}", user.tg_id, exc)
    finally:
        try:
            await status.delete()
        except Exception:
            pass
        await user.save()
