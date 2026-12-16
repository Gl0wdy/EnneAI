from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

main_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[
			InlineKeyboardButton(text='Статистика', callback_data='admin:stats'),
			InlineKeyboardButton(text='Пользователи', callback_data='admin:users')
		],
		[
			InlineKeyboardButton(text='Рассылка', callback_data='admin:broadcast'),
			InlineKeyboardButton(text='Модели', callback_data='admin:models')
		],
		[
			InlineKeyboardButton(text='Обновить', callback_data='admin:refresh'),
			InlineKeyboardButton(text='Логи', callback_data='admin:logs')
		]
	]
)

back_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[InlineKeyboardButton(text='Назад', callback_data='admin:back')]
	]
)

models_keyboard = InlineKeyboardMarkup(
	inline_keyboard=[
		[InlineKeyboardButton(text='Основная модель', callback_data='admin:model:primary')],
		[InlineKeyboardButton(text='Requery модель', callback_data='admin:model:secondary')],
		[InlineKeyboardButton(text='Назад', callback_data='admin:back')]
	]
)