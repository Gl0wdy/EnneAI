from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from enneai.telegram.utils.custom_emoji import EMOJI_IDS


def _mode_label(mode: str) -> str:
    return "RAG" if mode == "rag" else "Context"


def _truncate(text: str, limit: int = 32) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _button(text: str, callback_data: str, icon: str):
    return InlineKeyboardButton(
        text=text,
        callback_data=callback_data,
        icon_custom_emoji_id=EMOJI_IDS[icon],
    )


def build_typologies_keyboard(
    owned,
    active_id: str | None,
    can_edit: bool,
    public_count: int = 0,
):
    rows = []

    for typology in owned:
        active = typology.id == active_id
        visibility = "публичная" if typology.is_public else "приватная"
        rows.append(
            [
                _button(
                    _truncate(
                        f"{typology.name} ({_mode_label(typology.mode)}, {visibility})"
                    ),
                    f"ptyp:activate:{typology.id}",
                    "yes" if active else "folder",
                )
            ]
        )
        if can_edit:
            rows.append(
                [
                    _button("Редактировать", f"ptyp:edit:{typology.id}", "edit"),
                    _button("Удалить", f"ptyp:delete:{typology.id}", "clear"),
                ]
            )

    rows.append(
        [
            _button(
                f"Публичная библиотека ({public_count})",
                "ptyp:library:0",
                "unlock",
            )
        ]
    )

    if can_edit:
        rows.append(
            [_button("Создать типологию", "ptyp:create", "add")]
        )
    else:
        rows.append(
            [_button("Оформить Premium", "premium:menu", "star")]
        )

    if active_id:
        rows.append(
            [_button("Отключить личную типологию", "ptyp:deactivate", "no")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_public_library_keyboard(
    typologies,
    active_id: str | None,
    page: int,
    total_pages: int,
    owners: dict[int, str],
    viewer_id: int,
):
    rows = []
    for typology in typologies:
        active = typology.id == active_id
        owner = owners.get(typology.owner_id, str(typology.owner_id))
        suffix = " (ваша)" if typology.owner_id == viewer_id else ""
        rows.append(
            [
                _button(
                    _truncate(
                        f"{typology.name} ({_mode_label(typology.mode)}) — {owner}{suffix}",
                        60,
                    ),
                    f"ptyp:lib_pick:{typology.id}:{page}",
                    "yes" if active else "unlock",
                )
            ]
        )
    nav_row = []
    if total_pages > 1:
        if page > 0:
            nav_row.append(_button("Назад", f"ptyp:library:{page - 1}", "back"))
        nav_row.append(
            InlineKeyboardButton(
                text=f"{page + 1}/{total_pages}",
                callback_data="ptyp:noop",
            )
        )
        if page < total_pages - 1:
            nav_row.append(_button("Вперёд", f"ptyp:library:{page + 1}", "next"))
    if nav_row:
        rows.append(nav_row)
    rows.append(
        [_button("К списку типологий", "ptyp:menu", "back")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_edit_keyboard(typology):
    rows = [
        [
            _button("Название", f"ptyp:edit_name:{typology.id}", "edit"),
            _button("Описание", f"ptyp:edit_desc:{typology.id}", "chat"),
        ],
        [
            _button(
                "Сделать приватной" if typology.is_public else "Сделать публичной",
                f"ptyp:toggle_public:{typology.id}",
                "lock" if typology.is_public else "unlock",
            )
        ],
        [
            _button("Добавить файлы", f"ptyp:add_files:{typology.id}", "add")
        ],
    ]
    for index, filename in enumerate(typology.files):
        rows.append(
            [
                _button(
                    _truncate(filename, 48),
                    f"ptyp:delfile:{typology.id}:{index}",
                    "clear",
                )
            ]
        )
    rows.append(
        [_button("К списку типологий", "ptyp:menu", "back")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_mode_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("RAG", "ptyp:mode:rag", "search")],
            [_button("Context", "ptyp:mode:context", "edit")],
            [_button("Отмена", "ptyp:cancel", "no")],
        ]
    )


def build_files_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("Готово", "ptyp:done", "yes")],
            [_button("Отмена", "ptyp:cancel", "no")],
        ]
    )


def build_back_keyboard():
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button("К списку", "ptyp:menu", "back")]
        ]
    )


def build_edit_back_keyboard(typology_id: str):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _button(
                    "Назад к редактированию",
                    f"ptyp:edit:{typology_id}",
                    "back",
                )
            ]
        ]
    )
