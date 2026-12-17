from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from enneai.db.models import Group
from enneai.telegram.utils.custom_emoji import EMOJI_IDS


GROUP_FLOODWAIT_VALUES = (0, 5, 10, 15, 30, 60, 120)


def next_floodwait(value: int) -> int:
    values = GROUP_FLOODWAIT_VALUES
    if value not in values:
        values = tuple(sorted((*values, value)))
    return values[(values.index(value) + 1) % len(values)]


def build_group_settings_keyboard(group: Group):
    builder = InlineKeyboardBuilder()

    systems = ['ennea', 'socio', 'psychosophy', 'jungian']
    next_system = systems[(systems.index(group.system) + 1) % len(systems)]
    reasoning = ['low', 'medium', 'high']
    next_reasoning = reasoning[(reasoning.index(group.reasoning) + 1) % len(reasoning)]
    next_floodwait_value = next_floodwait(group.floodwait)

    builder.button(
        text=f'Типология > {next_system}',
        callback_data=f'gsettings:system:{next_system}',
        icon_custom_emoji_id="5258334872878980409"
    )
    builder.button(
        text=f'Рассуждение > {next_reasoning}',
        callback_data=f'gsettings:reasoning:{next_reasoning}',
        icon_custom_emoji_id="5172398207988139299"
    )
    builder.button(
        text=f'Флудвейт > {next_floodwait_value} сек',
        callback_data=f'gsettings:floodwait:{next_floodwait_value}',
        icon_custom_emoji_id="5370546867786523009"
    )
    builder.adjust(1)

    return builder.as_markup()


def build_group_register_keyboard(bot_username: str | None):
    if not bot_username:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text='Открыть бота в личных сообщениях',
                    url=f'https://t.me/{bot_username}',
                    icon_custom_emoji_id=EMOJI_IDS['bot'],
                )
            ]
        ]
    )
