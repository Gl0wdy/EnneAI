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
from enneai.db.repositories import (
    UserMessageRepository,
    UserRepository,
    UserMessage,
    GroupMessageRepository,
    GroupMessage,
    GroupRepository,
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
from enneai.telegram.utils.custom_emoji import CustomEmojis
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
user_rep = UserRepository()
encryptor = Encryptor(ENCRYPTION_KEY)
active_requests: set[int] = set()


def has_google_docs_link(message: Message) -> bool:
    return find_google_docs_url(message.text) is not None


async def refresh_quota(user: User) -> None:
    current_quota_date = quota_date()
    if user.burmaldate != current_quota_date:
        user.request_remain = user.request_limit
        user.questionnaire_remain = user.questionnaire_limit
        user.burmaldate = current_quota_date
        await user.save()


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
    content = Text(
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
        " опросников на сегодня."
    )

    await message.answer(**content.as_kwargs())

def build_settings_message(user: User):
    text = Text(
        CustomEmojis.settings,
        Bold(' Настройки:\n'),
        f'$ Режим > {user.settings.mode}\n',
        f'- Уровень рассуждения > {user.settings.reasoning}\n',
        f'- База знаний > {user.settings.system}\n',
        f'- Re-query > {["❌ OFF", "✅ ON"][user.settings.requery]}\n',
        f'$ LLM Модель > {user.settings.model or get_primary_model()}\n'
    )
    return text.as_kwargs()

@router.message(
    or_f(
        Command('settings'),
        F.text == 'Настройки'
    )
)
async def show_settings_handler(message: Message, user: User):
    text = build_settings_message(user)
    await message.answer(
        **text, 
        reply_markup=user_kb.build_settings_keyboard(user)
    )

@router.callback_query(F.data.startswith('settings'))
async def switch_settings_handler(callback: CallbackQuery, user: User, state: FSMContext):
    _, field, value = callback.data.split(':')
    match field:
        case 'mode':
            user.settings.mode = value
        case 'reasoning':
            user.settings.reasoning = value
        case 'system':
            user.settings.system = value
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
        case 'model':
            text = (
                "Список бесплатных моделей доступен по [ссылке](https://openrouter.ai/models?max_price=0&output_modalities=text)\n"
                "Введите название модели, которую хотите использовать (например, _nvidia/nemotron-3.5-lightning:free_).\n"
                "Это может сказаться на работе бота, так что используйте с осторожностью. Если хотите сбросить модель на дефолтную, просто нажмите на кнопку."
            )
            await callback.message.reply(
                text, 
                reply_markup=user_kb.build_reply_keyboard('По умолчанию')
            )
            await state.set_state(fsm.CommandStates.waiting_for_model)
            await callback.answer()
            return
        case _:
            await callback.answer('Неизвестная настройка.')
            
    await user.save()
    text = build_settings_message(user)
    await callback.message.edit_text(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user)
    )

    await callback.answer(f'Вы успешно сменили {field}!')


@router.message(fsm.CommandStates.waiting_for_instructions)
async def instructions_handler(message: Message, user: User, state: FSMContext):
    if message.text == 'Без инструкций':
        user.settings.instructions = ''
    else:
        user.settings.instructions = message.text

    await user.save()
    text = build_settings_message(user)['text']
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user)
    )
    await state.clear()

@router.message(fsm.CommandStates.waiting_for_model)
async def model_handler(message: Message, user: User, state: FSMContext):
    if message.text == 'По умолчанию':
        user.settings.model = ''
    else:
        user.settings.model = message.text

    await user.save()
    text = build_settings_message(user)['text']
    await message.answer(
        **text,
        reply_markup=user_kb.build_settings_keyboard(user)
    )
    await state.clear()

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
            user.request_remain = 40
            user.request_limit = 40
            user.encrypted_key = encryptor.encrypt(key)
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

@router.my_chat_member(F.new_chat_member.status == "member")
async def new_chat_handler(event: ChatMemberUpdated):
    await event.answer(
        (
            'Привет! Я типологический бот *Клаудио Наранхо*.\n'
            'Я храню историю чата (последние 150 сообщений, которые были написаны *после* моего добавления в группу) '
            'и на их основе могу типировать участников, проводить интерактивы и отвечать на вопросы в своём обычном режиме.\n'
            'Если вам нужна более высокая точность ответов, лучше напишите мне в ЛС.'
            'Чтобы спросить у меня что-нибудь, напиши "@typologyAIbot" и свой запрос.\n'
            'Настройки бота (флудвейт, алиасы и прочее) доступны через /settings.\n'
            'Сам бот работает *только с одной типологией одновременно*. Ее можно выбрать через /settings в ЛС (потому что для каждого выбранная типология индивидуальна, даже в групповом чате.)\n\n'
            '❗️*Перед началом нужно обязательно выдать Наранхо права администратора.*'
        )
    )


async def get_chat_history(user_id: int | None = None, group_id: int | None = None):
    if user_id and group_id:
        raise RuntimeError("Either a user id or a group id is required. Cannot use both.")

    if user_id:
        chat = await message_rep.get_all(UserMessage.user_id == user_id)
    if group_id:
        chat = await group_rep.get_all(GroupMessage.group.id == group_id)

    chat_history = []
    for msg in chat:
        if user_id:
            user_content = msg.user_query
        if group_id:
            user_content = (
                f'META:\ndate:{msg.created_at}\nsystem: {msg.system}\n'
                f'from user: {msg.user_id}\n\nCONTENT: {msg.user_query}'
            )
        chat_history.extend(
            (
                {'role': 'user', 'content': user_content},
                {'role': 'assistant', 'content': msg.response}
            )
        )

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
    if user.tg_id != TELEGRAM_ADMIN_ID and user.questionnaire_remain <= 0:
        await message.answer(
            f'*Лимит опросников на сегодня исчерпан* ({user.questionnaire_limit}). '
            'Лимиты сбрасываются в 03:00 по МСК.'
        )
        return
    if user.tg_id in active_requests:
        await message.answer('Ваш предыдущий запрос ещё обрабатывается. Пожалуйста, подождите.')
        return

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
        )

        await status.edit_text('Ищу материалы по предполагаемым типам в базе знаний...')
        rag_data = await retrieve_questionnaire_context(queries, user.settings.system)

        await status.edit_text('Формирую итоговый разбор...')
        chunks = await keychain.rotate(
            questionnaire_model.response,
            preferred_key=preferred_key,
            model=user.settings.model,
            questionnaire=content,
            rag_data=rag_data,
            typology=user.settings.system,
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
        if user.tg_id != TELEGRAM_ADMIN_ID:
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
    if user.request_remain < request_cost and user.tg_id != TELEGRAM_ADMIN_ID:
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

    chat_history = await get_chat_history(user.tg_id)
    chat_history = [
        {'role': 'system', 'content': f'Additional instructions from USER: {user.settings.instructions}'}
    ] + chat_history[-25:]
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
                        history=chat_history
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
                        history=chat_history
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
    if user.request_remain <= 0 and user.tg_id != TELEGRAM_ADMIN_ID:
        await message.answer(
            f'*Ваш лимит запросов на сегодня был исчерпан* ({user.request_limit}). '
            'Лимиты сбрасываются в 03:00 по МСК.'
        )
        return

    group = await group_repo.get_by_id(message.chat.id)
    if group is None:
        group = await group_repo.create(
            id=message.chat.id,
            name=message.chat.title or str(message.chat.id),
        )

    query = message.text or ''
    bot = await message.bot.me()
    mentioned = any(
        query.lower().startswith('@' + alias.lower())
        for alias in [*group.bot_aliases, bot.username]
        if alias
    )

    if not mentioned:
        await group_rep.create(
            group=group,
            user_id=user.tg_id,
            user_query=query,
            response='',
            rag_context='',
            system=user.settings.system,
        )
        return

    now = dt.now(timezone.utc)
    elapsed = (now - group.last_request).total_seconds()
    if elapsed < group.floodwait:
        await message.answer(f'Ограничение на весь чат: подождите {int(group.floodwait - elapsed)} секунд')
        return

    preferred_key = None
    if user.encrypted_key:
        try:
            preferred_key = encryptor.decrypt(user.encrypted_key)
        except Exception as exc:
            logger.warning("Не удалось расшифровать пользовательский ключ {}: {}", user.tg_id, exc)

    chat_history = await get_chat_history(group_id=message.chat.id)
    msg = None
    try:
        if user.settings.requery:
            content = Text(CustomEmojis.rika_thinking, " Наранхо переделывает ваш запрос...")
            msg = await message.answer(**content.as_kwargs())
            rag_query = await keychain.rotate(
                naranjo.requery,
                preferred_key=preferred_key,
                typology=user.settings.system,
                query=query,
                history=chat_history
            )
            if rag_query == 'None':
                await msg.edit_text('Дополнительный поиск не требуется. Формирую ответ...')
            else:
                await msg.edit_text(f'Уточняю информацию по запросу _"{rag_query}"_. Формирую ответ...')
        else:
            rag_query = query

        rag_data, result = await keychain.rotate(
            naranjo.response,
            preferred_key=preferred_key,
            model=user.settings.model,
            rag_query=rag_query,
            query=query,
            history=chat_history,
            typology=user.settings.system,
            username=user.username,
            typologies=user.typologies,
            reasoning_effort=user.settings.reasoning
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
            system=user.settings.system,
        )
        user.request_remain = max(0, user.request_remain - (2 if user.settings.requery else 1))
        await message.answer_rich(
            InputRichMessage(markdown=f'>{response_text}')
        )
    except Exception as exc:
        await message.answer(
            f'Произошла ошибка при обработке запроса: {exc}.\n'
            f'Осталось запросов на сегодня: {user.request_remain}.',
            parse_mode=None
        )
        logger.exception("Error processing group request for user {}: {}", user.tg_id, exc)
    finally:
        if msg is not None:
            try:
                await msg.delete()
            except Exception:
                pass
        await user.save()
