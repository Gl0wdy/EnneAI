from aiogram.types import (
    KeyboardButton, ReplyKeyboardMarkup,
    InlineKeyboardButton, InlineKeyboardMarkup
)
from aiogram.utils.keyboard import ReplyKeyboardBuilder, InlineKeyboardBuilder

from enneai.db import User
from enneai.telegram.utils.custom_emoji import EMOJI_IDS


main_menu_keyboard = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text='Профиль', icon_custom_emoji_id='5258011929993026890'),
            KeyboardButton(text='Настройки', icon_custom_emoji_id='5258096772776991776'),
        ],
        [
            KeyboardButton(text='Типологии', icon_custom_emoji_id=EMOJI_IDS['folder']),
            KeyboardButton(text='Premium', icon_custom_emoji_id=EMOJI_IDS['star']),
        ],
    ],
    resize_keyboard=True
)

def build_username_keyboard(username: str):
    builder = ReplyKeyboardBuilder()
    builder.button(text=username)

    return builder.as_markup(resize_keyboard=True)

def build_reply_keyboard(*args: str) -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    for btn in args:
        builder.button(text=btn)

    return builder.as_markup(resize_keyboard=True)

register_key_keyboard = InlineKeyboardMarkup(
    inline_keyboard=[
        [InlineKeyboardButton(text='OpenRouter', url='https://openrouter.ai/settings/keys', icon_custom_emoji_id='5244496750244293014')],
        [InlineKeyboardButton(text='Зачем это нужно', url='https://teletype.in/@boneheaded/B9nP-6DV_im', icon_custom_emoji_id='5352989913358826882')]
    ]
)

def knowledge_options(user: User, personal_typologies=()):
    options = [
        ('ennea', 'ennea'),
        ('socio', 'socio'),
        ('psychosophy', 'psychosophy'),
        ('jungian', 'jungian'),
    ]
    for typology in personal_typologies:
        mode = 'RAG' if typology.mode == 'rag' else 'Context'
        options.append((f'personal:{typology.id}', f'{typology.name} ({mode})'))
    active_id = user.settings.personal_typology_id
    if active_id and any(t.id == active_id for t in personal_typologies):
        current = f'personal:{active_id}'
    else:
        current = user.settings.system
    return options, current


def knowledge_label(user: User, personal_typologies=()) -> str:
    options, current = knowledge_options(user, personal_typologies)
    for key, label in options:
        if key == current:
            return label
    return user.settings.system


def build_settings_keyboard(user: User, personal_typologies=()):
    builder = InlineKeyboardBuilder()

    next_mode = ['naranjo', 'jung'][user.settings.mode == 'naranjo']
    reasoning = ['low', 'medium', 'high']
    next_reasoning = reasoning[
        (reasoning.index(user.settings.reasoning) + 1) % len(reasoning)
    ]
    options, current = knowledge_options(user, personal_typologies)
    current_index = next(
        (index for index, (key, _) in enumerate(options) if key == current),
        0,
    )
    next_system, next_system_label = options[(current_index + 1) % len(options)]
    next_requery = ["on", "off"][user.settings.requery]

    builder.button(
        text=f'Режим > {next_mode}',
        callback_data=f'settings:mode:{next_mode}',
        icon_custom_emoji_id="5258093637450866522"
    )
    builder.button(
        text=f'Рассуждение > {next_reasoning}',
        callback_data=f'settings:reasoning:{next_reasoning}',
        icon_custom_emoji_id="5172398207988139299"
    )
    builder.button(
        text=f'БЗ > {next_system_label}',
        callback_data=f'settings:system:{next_system}',
        icon_custom_emoji_id="5258334872878980409"
    )
    builder.button(
        text=f'Re-query > {next_requery}', 
        callback_data=f'settings:requery:{next_requery}',
        icon_custom_emoji_id="5370546867786523009"
    )
    builder.button(
        text='Инструкции', 
        callback_data='settings:instructions',
        icon_custom_emoji_id="5258430848218176413"
    )
    builder.button(
        text='LLM Модель', 
        callback_data='settings:model',
        icon_custom_emoji_id="5323761960829862762"
    )
    builder.adjust(2)

    return builder.as_markup()

def _model_button_text(name: str, limit: int = 55) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


def build_model_menu_keyboard(models, page: int, total_pages: int, has_custom_model: bool):
    builder = InlineKeyboardBuilder()
    for index, model in enumerate(models):
        builder.row(
            InlineKeyboardButton(
                text=_model_button_text(model.get("name") or model["id"]),
                callback_data=f"settings:mi:{page}:{index}",
                icon_custom_emoji_id=EMOJI_IDS["chat"],
            )
        )
    if total_pages > 1:
        nav = []
        if page > 0:
            nav.append(InlineKeyboardButton(
                text="Назад",
                callback_data=f"settings:model_page:{page - 1}",
                icon_custom_emoji_id=EMOJI_IDS["back"],
            ))
        nav.append(InlineKeyboardButton(
            text=f"{page + 1}/{total_pages}",
            callback_data="settings:noop",
        ))
        if page < total_pages - 1:
            nav.append(InlineKeyboardButton(
                text="Вперёд",
                callback_data=f"settings:model_page:{page + 1}",
                icon_custom_emoji_id=EMOJI_IDS["next"],
            ))
        builder.row(*nav)
    builder.row(
        InlineKeyboardButton(
            text="Сбросить на модель по умолчанию",
            callback_data="settings:model_default",
            icon_custom_emoji_id=EMOJI_IDS["refresh"],
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="Ввести ID вручную",
            callback_data="settings:model_manual",
            icon_custom_emoji_id=EMOJI_IDS["edit"],
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="Назад к настройкам",
            callback_data="settings:menu",
            icon_custom_emoji_id=EMOJI_IDS["back"],
        )
    )
    return builder.as_markup()


def build_model_detail_keyboard(page: int, index: int, is_selected: bool):
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Текущая модель" if is_selected else "Выбрать эту модель",
                    callback_data=f"settings:mp:{page}:{index}",
                    icon_custom_emoji_id=EMOJI_IDS["yes"] if is_selected else EMOJI_IDS["star"],
                )
            ],
            [
                InlineKeyboardButton(
                    text="К списку моделей",
                    callback_data=f"settings:model_page:{page}",
                    icon_custom_emoji_id=EMOJI_IDS["back"],
                )
            ],
            [
                InlineKeyboardButton(
                    text="Назад к настройкам",
                    callback_data="settings:menu",
                    icon_custom_emoji_id=EMOJI_IDS["settings"],
                )
            ],
        ]
    )
