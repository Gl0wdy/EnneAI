from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from enneai.telegram.utils.custom_emoji import EMOJI_IDS


def _btn(text: str, callback_data: str, icon: str):
	return InlineKeyboardButton(
		text=text,
		callback_data=callback_data,
		icon_custom_emoji_id=EMOJI_IDS[icon],
	)


main_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[
			_btn('Статистика', 'admin:stats', 'stats'),
			_btn('Пользователи', 'admin:users', 'profile'),
		],
		[
			_btn('Рассылка', 'admin:broadcast', 'chat'),
			_btn('Модели', 'admin:models', 'settings'),
		],
		[
			_btn('Админы', 'admin:admins', 'users'),
			_btn('Выдать Premium', 'admin:premium', 'star'),
		],
		[
			_btn('Обновить', 'admin:refresh', 'refresh'),
			_btn('Логи', 'admin:logs', 'document'),
		],
	]
)

back_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[_btn('Назад', 'admin:back', 'back')]
	]
)

models_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[_btn('Основная модель', 'admin:model:primary', 'edit')],
		[_btn('Requery модель', 'admin:model:secondary', 'refresh')],
		[_btn('Назад', 'admin:back', 'back')],
	]
)

admins_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[_btn('Выдать админа', 'admin:add_admin', 'profile')],
		[_btn('Назад', 'admin:back', 'back')],
	]
)


def _admin_model_button(text: str, callback_data: str, icon: str):
	return InlineKeyboardButton(
		text=text if len(text) <= 55 else text[:54] + "…",
		callback_data=callback_data,
		icon_custom_emoji_id=EMOJI_IDS[icon],
	)


def build_admin_model_menu_keyboard(models, field: str, page: int, total_pages: int):
	builder = InlineKeyboardBuilder()
	for index, model in enumerate(models):
		name = model.get("name") or model["id"]
		builder.row(
			_admin_model_button(
				name,
				f"admin:mi:{field}:{page}:{index}",
				"chat",
			)
		)
	if total_pages > 1:
		nav = []
		if page > 0:
			nav.append(_admin_model_button(
				"Назад",
				f"admin:mpage:{field}:{page - 1}",
				"back",
			))
		nav.append(InlineKeyboardButton(
			text=f"{page + 1}/{total_pages}",
			callback_data="admin:noop",
		))
		if page < total_pages - 1:
			nav.append(_admin_model_button(
				"Вперёд",
				f"admin:mpage:{field}:{page + 1}",
				"next",
			))
		builder.row(*nav)
	builder.row(
		_admin_model_button(
			"Сбросить на модель из конфига",
			f"admin:mreset:{field}",
			"refresh",
		)
	)
	builder.row(
		_admin_model_button(
			"Ввести ID вручную",
			f"admin:mmanual:{field}",
			"edit",
		)
	)
	builder.row(
		_admin_model_button("Назад к моделям", "admin:models", "back")
	)
	return builder.as_markup()


def build_admin_model_detail_keyboard(field: str, page: int, index: int, is_selected: bool):
	return InlineKeyboardMarkup(
		inline_keyboard=[
			[_admin_model_button(
				"Текущая глобальная модель" if is_selected else "Выбрать эту модель",
				f"admin:mpick:{field}:{page}:{index}",
				"yes" if is_selected else "star",
			)],
			[_admin_model_button(
				"К списку моделей",
				f"admin:mpage:{field}:{page}",
				"back",
			)],
			[_admin_model_button("Назад к моделям", "admin:models", "back")],
		]
	)
