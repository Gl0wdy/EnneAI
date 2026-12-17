import asyncio
from io import BytesIO
from pathlib import Path

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, and_f, or_f
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from enneai.ai.rag import storage
from enneai.db.models import PersonalTypology
from enneai.db.repositories import PersonalTypologyRepository, UserRepository
from enneai.permissions import is_privileged_user
from enneai.premium import is_premium_active
import enneai.telegram.fsm as fsm
import enneai.telegram.keyboards.typologies as typ_kb
import enneai.telegram.keyboards.user as user_kb
from enneai.telegram.utils.custom_emoji import html_with_emoji
from enneai.utils.logger import logger
from enneai.utils.personal_rag import (
    delete_personal_file,
    ingest_personal_text,
)
from enneai.utils.questionnaire import (
    MAX_DOCUMENT_BYTES,
    SUPPORTED_DOCUMENT_EXTENSIONS,
    QuestionnaireReadError,
    extract_questionnaire_text,
)


typology_router = Router(name="typologies")
_typology_rep = PersonalTypologyRepository()
_user_rep = UserRepository()


async def answer_html(target: Message, text: str, **kwargs):
    return await target.answer(html_with_emoji(text), parse_mode="HTML", **kwargs)


async def edit_html(target: Message, text: str, **kwargs):
    return await target.edit_text(html_with_emoji(text), parse_mode="HTML", **kwargs)


MAX_TYPOLOGIES_PER_USER = 10
MAX_PERSONAL_CONTEXT_CHARS = 40_000
MAX_DESCRIPTION_CHARS = 200
LIBRARY_PAGE_SIZE = 5

TYPOLOGIES_HELP = (
    "📚 *Личные и публичные типологии*\n\n"
    "Здесь можно выбрать свою или публичную кастомную типологию, а также создать собственную.\n\n"
    "🔎 *RAG* — файлы разбиваются на фрагменты, индексируются в векторной базе, "
    "и при каждом запросе бот ищет только самые релевантные куски. "
    "Лучше для больших книг, методик и длинных текстов — контекст не раздувается. "
    "Работает в режиме Наранхо и при анализе опросников.\n\n"
    "📝 *Context* — весь текст файлов целиком добавляется в системный промпт каждого запроса. "
    "Лучше для коротких описаний, правил и своих систем (до 40 000 символов). "
    "Модель всегда видит весь текст, но чем он больше, тем дороже и медленнее запрос. "
    "Работает во всех режимах, включая Юнга.\n\n"
    "🌍 *Публичная* типология видна всем пользователям в публичной библиотеке, "
    "они могут её выбирать и использовать. 🔒 *Приватная* доступна только вам.\n\n"
    "Выбирать и использовать свои и публичные типологии можно с любой подпиской. "
    "Создавать свои типологии, загружать/удалять файлы, менять название, описание "
    "и публичность может только владелец с активным *Premium*.\n\n"
    "Форматы файлов: PDF, DOCX, TXT, MD (до 20 МБ). Максимум типологий у пользователя: "
    f"{MAX_TYPOLOGIES_PER_USER}. Активная личная типология заменяет базу знаний из /settings."
)


def _mode_label(mode: str) -> str:
    return "RAG" if mode == "rag" else "Context"


def _can_edit(user) -> bool:
    return is_premium_active(user) or is_privileged_user(user)


def _ensure_file_texts(typology: PersonalTypology) -> None:
    if not typology.file_texts and typology.text:
        legacy_name = typology.files[0] if typology.files else "legacy"
        typology.file_texts[legacy_name] = typology.text
        if not typology.files:
            typology.files.append(legacy_name)


def _rebuild_context_text(typology: PersonalTypology) -> None:
    parts = []
    for filename in typology.files:
        if filename in typology.file_texts:
            parts.append(f"[{filename}]\n{typology.file_texts[filename]}")
    for filename, text in typology.file_texts.items():
        if filename not in typology.files:
            parts.append(f"[{filename}]\n{text}")
    typology.text = "\n\n---\n\n".join(parts)


async def _render_menu(user) -> tuple[str, object]:
    owned = await _typology_rep.list_by_owner(user.tg_id)
    public_all = await _typology_rep.list_public()
    selectable = {t.id for t in [*owned, *public_all]}

    active_id = user.settings.personal_typology_id
    if active_id and active_id not in selectable:
        user.settings.personal_typology_id = None
        await user.save()
        active_id = None

    lines = [TYPOLOGIES_HELP, ""]
    if owned:
        lines.append("*Ваши типологии:*")
        for typology in owned:
            mark = "✅" if typology.id == active_id else "•"
            visibility = "🌍 публичная" if typology.is_public else "🔒 приватная"
            description = f" — {typology.description}" if typology.description else ""
            lines.append(
                f"{mark} *{typology.name}* ({_mode_label(typology.mode)}, {visibility})"
                f"{description}"
            )
    else:
        lines.append("*Ваши типологии:* пока нет.")

    lines.append("")
    if public_all:
        lines.append(
            f"*🌍 Публичная библиотека:* {len(public_all)} шт. — откройте кнопкой ниже."
        )
    else:
        lines.append("*🌍 Публичная библиотека:* пока пусто.")

    can_edit = _can_edit(user)
    keyboard = typ_kb.build_typologies_keyboard(
        owned,
        active_id,
        can_edit,
        public_count=len(public_all),
    )
    return "\n".join(lines), keyboard


async def _render_library(user, page: int) -> tuple[str, object]:
    public_all = await _typology_rep.list_public()
    total_pages = max(1, (len(public_all) + LIBRARY_PAGE_SIZE - 1) // LIBRARY_PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    chunk = public_all[page * LIBRARY_PAGE_SIZE:(page + 1) * LIBRARY_PAGE_SIZE]

    owners = {}
    for typology in chunk:
        if typology.owner_id not in owners:
            owner = await _user_rep.get_by_telegram_id(typology.owner_id)
            owners[typology.owner_id] = owner.username if owner else str(typology.owner_id)

    lines = [
        "🌍 *Публичная библиотека типологий*\n",
        "Публичные типологии пользователей. Выбрать и использовать их можно с любой подпиской — "
        "нажмите на типологию, чтобы сделать её активной.\n",
    ]
    if not chunk:
        lines.append(
            "Пока нет публичных типологий.\n\n"
            "Свою типологию можно сделать публичной в разделе «Типологии» → «Редактировать» → "
            "«🌍 Сделать публичной» (нужен Premium)."
        )
    else:
        for typology in chunk:
            owner = owners[typology.owner_id]
            mark = "✅" if typology.id == user.settings.personal_typology_id else "🌍"
            suffix = " (ваша)" if typology.owner_id == user.tg_id else ""
            description = f" — {typology.description}" if typology.description else ""
            lines.append(
                f"{mark} *{typology.name}* ({_mode_label(typology.mode)}) — {owner}{suffix}"
                f"{description}"
            )
    keyboard = typ_kb.build_public_library_keyboard(
        chunk,
        user.settings.personal_typology_id,
        page,
        total_pages,
        owners,
        user.tg_id,
    )
    return "\n".join(lines), keyboard


async def _send_library(target: Message, user, page: int = 0, *, edit: bool = False):
    text, keyboard = await _render_library(user, page)
    if edit and isinstance(target, Message):
        await edit_html(target, text, reply_markup=keyboard)
    else:
        await answer_html(target, text, reply_markup=keyboard)


async def _send_menu(target: Message, user, *, edit: bool = False):
    text, keyboard = await _render_menu(user)
    if edit and isinstance(target, Message):
        await edit_html(target, text, reply_markup=keyboard)
    else:
        await answer_html(target, text, reply_markup=keyboard)


def _render_edit_menu(typology: PersonalTypology) -> tuple[str, object]:
    description = typology.description or "не указано"
    visibility = "🌍 Публичная" if typology.is_public else "🔒 Приватная"
    files = "\n".join(f"• {name}" for name in typology.files) or "—"
    text = (
        f"✏️ *Редактирование типологии «{typology.name}»*\n\n"
        f"Описание: {description}\n"
        f"Режим: *{_mode_label(typology.mode)}*\n"
        f"Доступ: *{visibility}*\n"
        f"Файлы:\n{files}"
    )
    return text, typ_kb.build_edit_keyboard(typology)


async def _send_edit_menu(target: Message, typology: PersonalTypology, *, edit: bool = False):
    text, keyboard = _render_edit_menu(typology)
    if edit and isinstance(target, Message):
        await edit_html(target, text, reply_markup=keyboard)
    else:
        await answer_html(target, text, reply_markup=keyboard)


async def _finish_files(target: Message, user, state: FSMContext, *, edit: bool = False):
    data = await state.get_data()
    typology_id = data.get("typology_id")
    editing = bool(data.get("editing"))
    typology = await _typology_rep.get_owned(typology_id, user.tg_id) if typology_id else None
    await state.clear()

    if not editing:
        if typology is not None:
            empty = not typology.files if typology.mode == "rag" else not typology.text
            if empty:
                await typology.delete()
                if isinstance(target, Message):
                    await edit_html(target, "Файлы не загружены — типология не сохранена.")
                await _send_menu(target, user, edit=edit)
                return
        await _send_menu(target, user, edit=edit)
        return

    if typology is not None:
        await _send_edit_menu(target, typology, edit=edit)
    else:
        await _send_menu(target, user, edit=edit)


async def _cancel_files(target: Message, user, state: FSMContext, *, edit: bool = False):
    data = await state.get_data()
    typology_id = data.get("typology_id")
    editing = bool(data.get("editing"))
    typology = await _typology_rep.get_owned(typology_id, user.tg_id) if typology_id else None
    await state.clear()
    if typology is not None and not editing:
        if typology.mode == "rag":
            await storage.delete_category(typology.category)
        await typology.delete()
        typology = None
    if editing and typology is not None:
        await _send_edit_menu(target, typology, edit=edit)
    else:
        await _send_menu(target, user, edit=edit)


@typology_router.message(
    and_f(
        or_f(Command("typologies"), Command("typology"), F.text == "Типологии"),
        F.chat.type == ChatType.PRIVATE,
    )
)
async def typologies_handler(message: Message, user, state: FSMContext):
    await state.clear()
    await _send_menu(message, user)


@typology_router.callback_query(F.data == "ptyp:menu")
async def typologies_menu_callback(callback: CallbackQuery, user, state: FSMContext):
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_menu(callback.message, user, edit=True)
    await callback.answer()


@typology_router.callback_query(F.data.startswith("ptyp:library:"))
async def typology_library_callback(callback: CallbackQuery, user, state: FSMContext):
    await state.clear()
    try:
        page = int(callback.data.split(":")[2])
    except (ValueError, IndexError):
        page = 0
    if isinstance(callback.message, Message):
        await _send_library(callback.message, user, page, edit=True)
    await callback.answer()


@typology_router.callback_query(F.data == "ptyp:noop")
async def typology_library_noop_callback(callback: CallbackQuery, user):
    await callback.answer()


@typology_router.callback_query(F.data.startswith("ptyp:lib_pick:"))
async def typology_library_pick_callback(callback: CallbackQuery, user, state: FSMContext):
    parts = callback.data.split(":", 3)
    if len(parts) < 4:
        await callback.answer()
        return
    typology_id = parts[2]
    try:
        page = int(parts[3])
    except ValueError:
        page = 0
    typology = await _typology_rep.get_any(typology_id)
    if typology is None or not typology.is_public:
        await callback.answer("Типология больше недоступна.", show_alert=True)
        return
    user.settings.personal_typology_id = typology.id
    await user.save()
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_library(callback.message, user, page, edit=True)
    await callback.answer(f"Активна: {typology.name}")


@typology_router.callback_query(F.data == "ptyp:create")
async def typology_create_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer(
            "Создание и редактирование своих типологий доступно с Premium.",
            show_alert=True,
        )
        return
    owned = await _typology_rep.list_by_owner(user.tg_id)
    if len(owned) >= MAX_TYPOLOGIES_PER_USER:
        await callback.answer(
            f"Можно создать не более {MAX_TYPOLOGIES_PER_USER} своих типологий.",
            show_alert=True,
        )
        return
    await state.clear()
    await state.set_state(fsm.TypologyStates.waiting_for_name)
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            "Как назвать типологию? Напишите короткое название (до 40 символов).\n"
            "Для отмены отправьте /cancel.",
            reply_markup=typ_kb.build_back_keyboard(),
        )
    await callback.answer()


@typology_router.message(fsm.TypologyStates.waiting_for_name, F.chat.type == ChatType.PRIVATE)
async def typology_name_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        await answer_html(message, 
            "Создание своих типологий доступно с Premium.",
            reply_markup=user_kb.main_menu_keyboard,
        )
        return
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "отмена"):
        await state.clear()
        await answer_html(message, "Создание типологии отменено.", reply_markup=user_kb.main_menu_keyboard)
        return
    if not text or len(text) > 40:
        await answer_html(message, "Название должно быть от 1 до 40 символов. Попробуйте ещё раз.")
        return
    await state.update_data(typology_name=text)
    await state.set_state(fsm.TypologyStates.waiting_for_description)
    await answer_html(message, 
        f"Типология *{text}*.\n\n"
        f"Добавьте краткое описание (до {MAX_DESCRIPTION_CHARS} символов), чтобы другие пользователи "
        "понимали, о чём она. Отправьте /skip, чтобы оставить без описания."
    )


@typology_router.message(fsm.TypologyStates.waiting_for_description, F.chat.type == ChatType.PRIVATE)
async def typology_description_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        return
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "отмена"):
        await state.clear()
        await answer_html(message, "Создание типологии отменено.", reply_markup=user_kb.main_menu_keyboard)
        return
    if text.lower() in ("/skip", "пропустить", "-"):
        description = ""
    else:
        if len(text) > MAX_DESCRIPTION_CHARS:
            await answer_html(message, 
                f"Слишком длинное описание: максимум {MAX_DESCRIPTION_CHARS} символов."
            )
            return
        description = text
    await state.update_data(typology_description=description)
    await state.set_state(fsm.TypologyStates.waiting_for_mode)
    await answer_html(message, 
        "Выберите способ хранения:\n\n"
        "🔎 *RAG* — поиск по фрагментам ваших файлов. Подходит для больших материалов; "
        "работает в Наранхо и анализе опросников.\n"
        "📝 *Context* — весь текст добавляется в промпт каждого запроса. Подходит для небольших "
        "описаний и правил; работает во всех режимах, включая Юнга.",
        reply_markup=typ_kb.build_mode_keyboard(),
    )


@typology_router.message(fsm.TypologyStates.waiting_for_mode, F.chat.type == ChatType.PRIVATE)
async def typology_mode_text_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        return
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "отмена"):
        await state.clear()
        await answer_html(message, "Создание типологии отменено.", reply_markup=user_kb.main_menu_keyboard)
        return
    await answer_html(message, "Выберите режим кнопками под сообщением выше или отправьте /cancel.")


@typology_router.callback_query(F.data.startswith("ptyp:mode:"))
async def typology_mode_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        await callback.answer("Создание типологий доступно с Premium.", show_alert=True)
        return
    data = await state.get_data()
    name = data.get("typology_name")
    description = data.get("typology_description", "")
    if not name:
        await callback.answer("Сессия создания истекла. Начните заново.", show_alert=True)
        await state.clear()
        return
    mode = callback.data.split(":")[2]
    if mode not in ("rag", "context"):
        await callback.answer("Неизвестный режим.", show_alert=True)
        return

    typology = PersonalTypology(
        owner_id=user.tg_id,
        name=name,
        description=description,
        mode=mode,
    )
    typology.category = f"personal_{user.tg_id}_{typology.id}"
    await typology.save()
    await state.set_state(fsm.TypologyStates.waiting_for_files)
    await state.update_data(
        typology_id=typology.id,
        typology_name=name,
        typology_mode=mode,
        editing=False,
    )
    if isinstance(callback.message, Message):
        limit_note = (
            "Текст из файлов будет включён в промпт целиком (до 40 000 символов)."
            if mode == "context"
            else "Файлы будут проиндексированы для RAG-поиска."
        )
        await edit_html(callback.message, 
            f"Типология *{name}* ({_mode_label(mode)}) создана.\n"
            f"{limit_note}\n\n"
            "Пришлите файлы: PDF, DOCX, TXT или MD (можно несколько по очереди). "
            "Когда закончите — нажмите *Готово* или отправьте /done.",
            reply_markup=typ_kb.build_files_keyboard(),
        )
    await callback.answer()


@typology_router.message(
    fsm.TypologyStates.waiting_for_files,
    and_f(F.document, F.chat.type == ChatType.PRIVATE),
)
async def typology_file_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        await answer_html(message, 
            "Загрузка файлов в свои типологии доступна с Premium.",
            reply_markup=user_kb.main_menu_keyboard,
        )
        return
    data = await state.get_data()
    typology_id = data.get("typology_id")
    typology = await _typology_rep.get_owned(typology_id, user.tg_id) if typology_id else None
    if typology is None:
        await state.clear()
        await answer_html(message, "Типология не найдена. Начните заново.", reply_markup=user_kb.main_menu_keyboard)
        return

    document = message.document
    filename = document.file_name or "file"
    suffix = Path(filename).suffix.lower()
    if suffix not in SUPPORTED_DOCUMENT_EXTENSIONS:
        await answer_html(message, "Неподдерживаемый формат. Нужны PDF, DOCX, TXT или MD.")
        return
    if document.file_size and document.file_size > MAX_DOCUMENT_BYTES:
        await answer_html(message, "Файл слишком большой. Максимальный размер — 20 МБ.")
        return

    status = await answer_html(message, "Читаю и обрабатываю файл...")
    try:
        buffer = BytesIO()
        await message.bot.download(document, destination=buffer)
        text = await asyncio.to_thread(
            extract_questionnaire_text,
            filename,
            buffer.getvalue(),
        )
        if typology.mode == "context":
            _ensure_file_texts(typology)
            current_chars = sum(len(value) for value in typology.file_texts.values())
            if current_chars + len(text) > MAX_PERSONAL_CONTEXT_CHARS:
                await edit_html(status, 
                    f"Не помещается в Context: лимит {MAX_PERSONAL_CONTEXT_CHARS} символов "
                    f"(сейчас {current_chars}, файл {len(text)}). "
                    "Сократите файл или создайте типологию в режиме RAG."
                )
                return
            typology.file_texts[filename] = text
            if filename not in typology.files:
                typology.files.append(filename)
            _rebuild_context_text(typology)
            await typology.save()
            await edit_html(status, 
                f"✅ Файл *{filename}* добавлен в Context "
                f"({len(text)} символов; всего {len(typology.text)}/{MAX_PERSONAL_CONTEXT_CHARS})."
            )
        else:
            chunks = await ingest_personal_text(
                text=text,
                filename=filename,
                owner_id=user.tg_id,
                typology_id=typology.id,
                typology_name=typology.name,
                category=typology.category,
            )
            await edit_html(status, 
                f"✅ Файл *{filename}* проиндексирован для RAG: {chunks} фрагментов."
            )
            if filename not in typology.files:
                typology.files.append(filename)
                await typology.save()
    except QuestionnaireReadError as exc:
        await edit_html(status, f"Не удалось прочитать файл: {exc}")
    except Exception as exc:
        logger.exception("Error adding file to personal typology {}: {}", typology.id, exc)
        await edit_html(status, "Не удалось обработать файл. Попробуйте ещё раз.")


@typology_router.message(fsm.TypologyStates.waiting_for_files, F.chat.type == ChatType.PRIVATE)
async def typology_files_text_handler(message: Message, user, state: FSMContext):
    text = (message.text or "").strip()
    if text.lower() in ("/done", "готово"):
        await _finish_files(message, user, state)
        return
    if text.lower() in ("/cancel", "отмена"):
        await _cancel_files(message, user, state)
        return
    await answer_html(message, "Пришлите файл (PDF, DOCX, TXT, MD) или нажмите *Готово*.")


@typology_router.callback_query(F.data == "ptyp:done")
async def typology_done_callback(callback: CallbackQuery, user, state: FSMContext):
    if isinstance(callback.message, Message):
        await _finish_files(callback.message, user, state, edit=True)
    await callback.answer()


@typology_router.callback_query(F.data == "ptyp:cancel")
async def typology_cancel_callback(callback: CallbackQuery, user, state: FSMContext):
    if isinstance(callback.message, Message):
        await _cancel_files(callback.message, user, state, edit=True)
    await callback.answer()


@typology_router.callback_query(F.data.startswith("ptyp:activate:"))
async def typology_activate_callback(callback: CallbackQuery, user, state: FSMContext):
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_any(typology_id)
    if typology is None or (typology.owner_id != user.tg_id and not typology.is_public):
        await callback.answer("Типология недоступна.", show_alert=True)
        return
    user.settings.personal_typology_id = typology.id
    await user.save()
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_menu(callback.message, user, edit=True)
    await callback.answer(f"Активна: {typology.name}")


@typology_router.callback_query(F.data == "ptyp:deactivate")
async def typology_deactivate_callback(callback: CallbackQuery, user, state: FSMContext):
    user.settings.personal_typology_id = None
    await user.save()
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_menu(callback.message, user, edit=True)
    await callback.answer("Личная типология отключена")


@typology_router.callback_query(F.data.startswith("ptyp:delete:"))
async def typology_delete_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Удаление своих типологий доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    if typology.mode == "rag":
        await storage.delete_category(typology.category)
    if user.settings.personal_typology_id == typology.id:
        user.settings.personal_typology_id = None
        await user.save()
    await typology.delete()
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_menu(callback.message, user, edit=True)
    await callback.answer("Типология удалена")


@typology_router.callback_query(F.data.startswith("ptyp:edit:"))
async def typology_edit_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Редактирование типологий доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    await state.clear()
    if isinstance(callback.message, Message):
        await _send_edit_menu(callback.message, typology, edit=True)
    await callback.answer()


@typology_router.callback_query(F.data.startswith("ptyp:edit_name:"))
async def typology_edit_name_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Редактирование доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    await state.set_state(fsm.TypologyStates.waiting_for_edit_name)
    await state.update_data(typology_id=typology.id)
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            f"Введите новое название типологии (сейчас: *{typology.name}*), до 40 символов.\n"
            "Для отмены отправьте /cancel.",
            reply_markup=typ_kb.build_edit_back_keyboard(typology.id),
        )
    await callback.answer()


@typology_router.message(fsm.TypologyStates.waiting_for_edit_name, F.chat.type == ChatType.PRIVATE)
async def typology_edit_name_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        return
    data = await state.get_data()
    typology = await _typology_rep.get_owned(data.get("typology_id"), user.tg_id)
    if typology is None:
        await state.clear()
        await answer_html(message, "Типология не найдена.", reply_markup=user_kb.main_menu_keyboard)
        return
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "отмена"):
        await state.clear()
        await _send_edit_menu(message, typology)
        return
    if not text or len(text) > 40:
        await answer_html(message, "Название должно быть от 1 до 40 символов.")
        return
    typology.name = text
    await typology.save()
    await state.clear()
    await _send_edit_menu(message, typology)


@typology_router.callback_query(F.data.startswith("ptyp:edit_desc:"))
async def typology_edit_desc_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Редактирование доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    await state.set_state(fsm.TypologyStates.waiting_for_edit_description)
    await state.update_data(typology_id=typology.id)
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            f"Введите новое краткое описание (до {MAX_DESCRIPTION_CHARS} символов).\n"
            "Отправьте /skip, чтобы убрать описание, или /cancel для отмены.",
            reply_markup=typ_kb.build_edit_back_keyboard(typology.id),
        )
    await callback.answer()


@typology_router.message(fsm.TypologyStates.waiting_for_edit_description, F.chat.type == ChatType.PRIVATE)
async def typology_edit_desc_handler(message: Message, user, state: FSMContext):
    if not _can_edit(user):
        await state.clear()
        return
    data = await state.get_data()
    typology = await _typology_rep.get_owned(data.get("typology_id"), user.tg_id)
    if typology is None:
        await state.clear()
        return
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "отмена"):
        await state.clear()
        await _send_edit_menu(message, typology)
        return
    if text.lower() in ("/skip", "пропустить", "-"):
        description = ""
    else:
        if len(text) > MAX_DESCRIPTION_CHARS:
            await answer_html(message, 
                f"Слишком длинное описание: максимум {MAX_DESCRIPTION_CHARS} символов."
            )
            return
        description = text
    typology.description = description
    await typology.save()
    await state.clear()
    await _send_edit_menu(message, typology)


@typology_router.callback_query(F.data.startswith("ptyp:toggle_public:"))
async def typology_toggle_public_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Изменение доступа доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    typology.is_public = not typology.is_public
    await typology.save()
    if isinstance(callback.message, Message):
        await _send_edit_menu(callback.message, typology, edit=True)
    await callback.answer(
        "Типология теперь публичная" if typology.is_public else "Типология теперь приватная"
    )


@typology_router.callback_query(F.data.startswith("ptyp:add_files:"))
async def typology_add_files_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Добавление файлов доступно с Premium.", show_alert=True)
        return
    typology_id = callback.data.split(":", 2)[2]
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    await state.set_state(fsm.TypologyStates.waiting_for_files)
    await state.update_data(typology_id=typology.id, editing=True)
    if isinstance(callback.message, Message):
        await edit_html(callback.message, 
            f"Добавление файлов в *{typology.name}* ({_mode_label(typology.mode)}).\n\n"
            "Пришлите файлы PDF, DOCX, TXT или MD. Когда закончите — нажмите *Готово*.",
            reply_markup=typ_kb.build_files_keyboard(),
        )
    await callback.answer()


@typology_router.callback_query(F.data.startswith("ptyp:delfile:"))
async def typology_delete_file_callback(callback: CallbackQuery, user, state: FSMContext):
    if not _can_edit(user):
        await callback.answer("Удаление файлов доступно с Premium.", show_alert=True)
        return
    _, _, typology_id, index_raw = callback.data.split(":", 3)
    typology = await _typology_rep.get_owned(typology_id, user.tg_id)
    if typology is None:
        await callback.answer("Типология не найдена.", show_alert=True)
        return
    try:
        index = int(index_raw)
        filename = typology.files[index]
    except (ValueError, IndexError):
        await callback.answer("Файл не найден.", show_alert=True)
        return

    if typology.mode == "rag":
        await delete_personal_file(typology.owner_id, typology.id, filename)
    else:
        _ensure_file_texts(typology)
        typology.file_texts.pop(filename, None)
        _rebuild_context_text(typology)
    typology.files.pop(index)
    await typology.save()
    if isinstance(callback.message, Message):
        await _send_edit_menu(callback.message, typology, edit=True)
    await callback.answer(f"Файл {filename} удалён")
