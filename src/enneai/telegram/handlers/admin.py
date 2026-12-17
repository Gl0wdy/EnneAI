import asyncio
from uuid import uuid4

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message, FSInputFile

from enneai.config import (
	TELEGRAM_ADMIN_ID,
	OPENROUTER_PRIMARY_MODEL,
	OPENROUTER_SECONDARY_MODEL,
)
from enneai.ai.llm.settings import (
	get_primary_model,
	get_secondary_model,
	update_model_settings,
)
from enneai.db.repositories import (
	AdminStatsSnapshotRepository,
	UserMessageRepository,
	UserRepository,
)
from enneai.telegram.keyboards import admin as admin_kb
from enneai.permissions import is_bot_admin
from enneai.premium import format_until, grant_premium, sync_user_limits
from enneai.utils.infographic import build_infographic
from enneai.utils.openrouter_models import fetch_free_models, format_context_length
from enneai.telegram.utils.custom_emoji import html_with_emoji
from enneai.utils.logger import logger
import enneai.telegram.fsm as fsm


admin_router = Router(name='admin')
user_rep = UserRepository()
message_rep = UserMessageRepository()
snapshot_rep = AdminStatsSnapshotRepository()


async def build_admin_overview() -> str:
	users = await user_rep.get_all()
	messages = await message_rep.get_all()
	active_users = sum(not user.new for user in users)
	requests_left = sum(user.request_remain for user in users)
	keys = sum(bool(user.encrypted_key) for user in users)
	await snapshot_rep.create(
		users_count=len(users),
		active_users=active_users,
		messages_count=len(messages),
		requests_left=requests_left,
	)

	return (
		'*Панель администратора*\n\n'
		f'Пользователей: *{len(users)}*\n'
		f'Заполнили профиль: *{active_users}*\n'
		f'Запросов обработано: *{len(messages)}*\n'
		f'Осталось запросов: *{requests_left}*\n'
		f'Ключей: *{keys}*\n'
		f'Основная модель: `{get_primary_model()}`\n'
		f'Requery модель: `{get_secondary_model()}`'
	)


def build_models_message() -> str:
	return (
		'*Модели OpenRouter*\n\n'
		f'Основная модель: `{get_primary_model()}`\n'
		f'Requery модель: `{get_secondary_model()}`\n\n'
		'Изменения применяются сразу для всех пользователей.'
	)


async def build_users_report() -> str:
	users = await user_rep.get_all()
	if not users:
		return '*Пользователи*\n\nПока нет зарегистрированных пользователей.'

	lines = ['*Пользователи*', '']
	for user in users[:50]:
		username = user.username or 'без имени'
		profile = 'готов' if not user.new else 'новый'
		lines.append(
			f'• `{user.tg_id}` {username} | {profile} | '
			f'{user.request_remain}/{user.request_limit}'
		)

	if len(users) > 50:
		lines.append(f'\nПоказаны первые 50 из {len(users)}.')
	return '\n'.join(lines)


async def build_admins_report() -> str:
	users = await user_rep.get_all()
	admin_ids = {TELEGRAM_ADMIN_ID}
	for user in users:
		if user.is_admin:
			admin_ids.add(user.tg_id)
	lines = ['*Администраторы бота*', '', f'• `{TELEGRAM_ADMIN_ID}` — главный админ (из .env)']
	for admin_id in sorted(admin_ids):
		if admin_id == TELEGRAM_ADMIN_ID:
			continue
		user = await user_rep.get_by_telegram_id(admin_id)
		name = user.username if user else 'без имени'
		lines.append(f'• `{admin_id}` — {name}')
	lines.append('')
	lines.append('Нажмите «Выдать админа», чтобы добавить администратора по Telegram ID.')
	return '\n'.join(lines)


ADMIN_MODEL_PAGE_SIZE = 6


def _admin_model_field_label(field: str) -> str:
	return 'основная' if field == 'primary' else 'requery'


def _admin_model_current(field: str) -> str:
	return get_primary_model() if field == 'primary' else get_secondary_model()


async def _show_admin_model_menu(target: Message, field: str, page: int = 0, *, edit: bool = False, notice: str = ''):
	try:
		models = await fetch_free_models()
	except Exception as exc:
		logger.warning("Failed to fetch OpenRouter free models: {}", exc)
		text = "⚠️ *Не удалось загрузить список бесплатных моделей OpenRouter.*"
		keyboard = admin_kb.build_admin_model_menu_keyboard([], field, 0, 1)
		if edit:
			await target.edit_text(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)
		else:
			await target.answer(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)
		return
	total_pages = max(1, (len(models) + ADMIN_MODEL_PAGE_SIZE - 1) // ADMIN_MODEL_PAGE_SIZE)
	page = max(0, min(page, total_pages - 1))
	chunk = models[page * ADMIN_MODEL_PAGE_SIZE:(page + 1) * ADMIN_MODEL_PAGE_SIZE]
	lines = [
		f"🤖 *Глобальная {_admin_model_field_label(field)} модель*",
		"",
		f"Сейчас: `{_admin_model_current(field)}`",
		"",
		"⚠️ *Внимание!* Изменения применятся сразу для всех пользователей. "
		"Меняйте модель только если понимаете, что делаете: неподходящая модель может отвечать хуже, "
		"не поддерживать нужные функции или быть недоступной.",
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
		lines.append("OpenRouter не вернул бесплатных текстовых моделей.")
	keyboard = admin_kb.build_admin_model_menu_keyboard(chunk, field, page, total_pages)
	text = "\n".join(lines)
	if edit:
		await target.edit_text(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)
	else:
		await target.answer(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)


async def _show_admin_model_detail(target: Message, field: str, page: int, index: int, *, edit: bool = False):
	try:
		models = await fetch_free_models()
	except Exception as exc:
		logger.warning("Failed to fetch OpenRouter free models: {}", exc)
		await target.answer('Не удалось загрузить список моделей. Попробуйте позже.')
		return
	total_pages = max(1, (len(models) + ADMIN_MODEL_PAGE_SIZE - 1) // ADMIN_MODEL_PAGE_SIZE)
	page = max(0, min(page, total_pages - 1))
	absolute_index = page * ADMIN_MODEL_PAGE_SIZE + index
	if absolute_index < 0 or absolute_index >= len(models) or index >= ADMIN_MODEL_PAGE_SIZE:
		await target.answer('Модель не найдена. Обновите список моделей.')
		return
	model = models[absolute_index]
	architecture = model.get('architecture') or {}
	input_modalities = ', '.join(architecture.get('input_modalities') or []) or '—'
	output_modalities = ', '.join(architecture.get('output_modalities') or []) or '—'
	params = ', '.join(model.get('supported_parameters') or []) or '—'
	description = (model.get('description') or 'Описание не указано.').strip()
	if len(description) > 900:
		description = description[:900].rstrip() + '…'
	is_selected = _admin_model_current(field) == model['id']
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
	keyboard = admin_kb.build_admin_model_detail_keyboard(field, page, index, is_selected)
	text = "\n".join(lines)
	if edit:
		await target.edit_text(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)
	else:
		await target.answer(html_with_emoji(text), parse_mode='HTML', reply_markup=keyboard)


@admin_router.message(Command('admin'))
async def admin_handler(message: Message):
	if message.from_user is None or not await is_bot_admin(message.from_user.id):
		return

	await message.answer(
		await build_admin_overview(),
		reply_markup=admin_kb.main_keyboard,
	)


@admin_router.callback_query(F.data.startswith('admin:'))
async def admin_callback_handler(callback: CallbackQuery, state: FSMContext, bot: Bot):
	if callback.from_user is None or not await is_bot_admin(callback.from_user.id):
		await callback.answer('Доступ запрещён', show_alert=True)
		return

	if callback.data is None or not isinstance(callback.message, Message):
		await callback.answer()
		return

	action = callback.data.split(':', 1)[1]
	if action == 'noop':
		await callback.answer()
		return
	if action.startswith(('mi:', 'mpage:', 'mpick:', 'mmanual:', 'mreset:')):
		parts = action.split(':')
		sub = parts[0]
		field = parts[1] if len(parts) > 1 else 'primary'
		if field not in ('primary', 'secondary'):
			await callback.answer('Неизвестная модель.', show_alert=True)
			return
		if sub == 'mpage':
			try:
				page = int(parts[2])
			except (ValueError, IndexError):
				page = 0
			await _show_admin_model_menu(callback.message, field, page, edit=True)
			await callback.answer()
			return
		if sub == 'mi':
			try:
				page, index = int(parts[2]), int(parts[3])
			except (ValueError, IndexError):
				await callback.answer('Некорректная модель.', show_alert=True)
				return
			await _show_admin_model_detail(callback.message, field, page, index, edit=True)
			await callback.answer()
			return
		if sub == 'mpick':
			try:
				page, index = int(parts[2]), int(parts[3])
			except (ValueError, IndexError):
				await callback.answer('Некорректная модель.', show_alert=True)
				return
			try:
				models = await fetch_free_models()
			except Exception:
				await callback.answer('Не удалось загрузить список моделей.', show_alert=True)
				return
			total_pages = max(1, (len(models) + ADMIN_MODEL_PAGE_SIZE - 1) // ADMIN_MODEL_PAGE_SIZE)
			page = max(0, min(page, total_pages - 1))
			absolute_index = page * ADMIN_MODEL_PAGE_SIZE + index
			if absolute_index < 0 or absolute_index >= len(models):
				await callback.answer('Модель не найдена.', show_alert=True)
				return
			model = models[absolute_index]
			if field == 'primary':
				await update_model_settings(primary_model=model['id'])
			else:
				await update_model_settings(secondary_model=model['id'])
			await _show_admin_model_menu(
				callback.message,
				field,
				page,
				edit=True,
				notice=f"Модель обновлена: {model.get('name') or model['id']}.",
			)
			await callback.answer('Глобальная модель обновлена')
			return
		if sub == 'mreset':
			if field == 'primary':
				await update_model_settings(primary_model=OPENROUTER_PRIMARY_MODEL)
			else:
				await update_model_settings(secondary_model=OPENROUTER_SECONDARY_MODEL)
			await _show_admin_model_menu(
				callback.message,
				field,
				0,
				edit=True,
				notice=f"Модель сброшена на значение из конфига: {_admin_model_current(field)}.",
			)
			await callback.answer('Модель сброшена')
			return
		if sub == 'mmanual':
			await state.set_state(fsm.AdminStates.waiting_for_model)
			await state.update_data(model_field=field)
			label = _admin_model_field_label(field)
			await callback.message.edit_text(
				f'⚠️ Отправьте ID {label} модели OpenRouter одним сообщением '
				'(например, `openai/gpt-4o-mini`).\n'
				'Меняйте только если понимаете, что делаете. Для отмены отправьте /cancel.',
				reply_markup=admin_kb.back_keyboard,
			)
			await callback.answer()
			return
	if action == 'back':
		await state.clear()
		action = 'stats'
	if action in ('back', 'refresh', 'stats'):
		await callback.message.edit_text(
			await build_admin_overview(),
			reply_markup=admin_kb.main_keyboard,
		)
	elif action == 'users':
		await callback.message.edit_text(
			await build_users_report(),
			reply_markup=admin_kb.back_keyboard,
		)
	elif action == 'admins':
		await state.clear()
		await callback.message.edit_text(
			await build_admins_report(),
			reply_markup=admin_kb.admins_keyboard,
		)
	elif action == 'add_admin':
		await state.set_state(fsm.AdminStates.waiting_for_admin_id)
		await callback.message.edit_text(
			'Отправьте Telegram ID пользователя, которому нужно выдать права администратора бота.\n'
			'Для отмены отправьте /cancel.',
			reply_markup=admin_kb.back_keyboard,
		)
	elif action == 'premium':
		await state.set_state(fsm.AdminStates.waiting_for_premium)
		await callback.message.edit_text(
			'Отправьте Telegram ID пользователя и срок Premium в месяцах через пробел.\n'
			'Пример: `5991429868 3` — выдать Premium на 3 месяца.\n'
			'`5991429868 0` — снять Premium.\n'
			'Для отмены отправьте /cancel.',
			reply_markup=admin_kb.back_keyboard,
		)
	elif action == 'models':
		await callback.message.edit_text(
			build_models_message(),
			reply_markup=admin_kb.models_keyboard,
		)
	elif action in ('model:primary', 'model:secondary'):
		field = action.split(':', 1)[1]
		await state.clear()
		await _show_admin_model_menu(callback.message, field, 0, edit=True)
	elif action == 'infographic':
		users = await user_rep.get_all()
		messages = await message_rep.get_all()
		snapshots = await snapshot_rep.get_all()
		await bot.send_document(
			callback.from_user.id,
			BufferedInputFile(
				build_infographic(users, messages, snapshots),
				filename='enneai-infographic.svg',
			),
			caption='Инфографика по текущей статистике EnneAI',
		)
	elif action == 'broadcast':
		await state.set_state(fsm.AdminStates.waiting_for_broadcast)
		await callback.message.edit_text(
			'Введите текст рассылки одним сообщением. Для отмены отправьте /cancel.',
			reply_markup=admin_kb.back_keyboard,
		)
	elif action == 'logs':
		input_file = FSInputFile('logs/app.log', filename='app.log')
		await bot.send_document(callback.from_user.id, input_file, caption='Логи бота')

	await callback.answer()


@admin_router.message(StateFilter(fsm.AdminStates.waiting_for_admin_id))
async def add_admin_handler(message: Message, state: FSMContext):
	if message.from_user is None or not await is_bot_admin(message.from_user.id):
		return
	text = (message.text or '').strip()
	if text.lower() == '/cancel':
		await state.clear()
		await message.answer('Выдача админки отменена.', reply_markup=admin_kb.main_keyboard)
		return
	try:
		admin_id = int(text)
	except ValueError:
		await message.answer('Нужен числовой Telegram ID. Попробуйте ещё раз или отправьте /cancel.')
		return
	if admin_id <= 0:
		await message.answer('Некорректный Telegram ID.')
		return
	if admin_id == TELEGRAM_ADMIN_ID:
		await state.clear()
		await message.answer('Этот пользователь уже главный администратор.', reply_markup=admin_kb.main_keyboard)
		return
	target = await user_rep.get_by_telegram_id(admin_id)
	if target is None:
		target = await user_rep.create(
			tg_id=admin_id,
			username=str(admin_id),
			is_admin=True,
			registered=True,
		)
	else:
		target.is_admin = True
		await target.save()
	await state.clear()
	await message.answer(
		f'Пользователь `{admin_id}` теперь администратор бота.',
		reply_markup=admin_kb.main_keyboard,
	)


@admin_router.message(StateFilter(fsm.AdminStates.waiting_for_premium))
async def grant_premium_handler(message: Message, state: FSMContext):
	if message.from_user is None or not await is_bot_admin(message.from_user.id):
		return
	text = (message.text or '').strip()
	if text.lower() == '/cancel':
		await state.clear()
		await message.answer('Выдача Premium отменена.', reply_markup=admin_kb.main_keyboard)
		return
	parts = text.split()
	if len(parts) != 2:
		await message.answer('Нужно два числа: `Telegram ID` и `месяцы` (0 — снять Premium).')
		return
	try:
		target_id = int(parts[0])
		months = int(parts[1])
	except ValueError:
		await message.answer('Оба значения должны быть числами.')
		return
	if target_id <= 0 or months < 0 or months > 60:
		await message.answer('Некорректный ID или срок (допустимо 0–60 месяцев).')
		return
	target = await user_rep.get_by_telegram_id(target_id)
	if target is None:
		target = await user_rep.create(
			tg_id=target_id,
			username=str(target_id),
			registered=True,
		)
	if months == 0:
		target.premium_until = None
		target.premium_plan = ''
		target.premium_charge_id = ''
		sync_user_limits(target)
		await target.save()
		await state.clear()
		await message.answer(
			f'Premium снят с пользователя `{target_id}`.',
			reply_markup=admin_kb.main_keyboard,
		)
		return
	await grant_premium(
		target,
		f'admin_{months}m',
		stars=0,
		charge_id=f'admin:{message.from_user.id}:{uuid4().hex}',
		is_test=True,
		months=months,
	)
	await state.clear()
	await message.answer(
		f'Premium выдан пользователю `{target_id}` на {months} мес.\n'
		f'Действует до: *{format_until(target)}*',
		reply_markup=admin_kb.main_keyboard,
	)


@admin_router.message(StateFilter(fsm.AdminStates.waiting_for_model))
async def model_handler(message: Message, state: FSMContext):
	if message.from_user is None or not await is_bot_admin(message.from_user.id):
		return
	text = (message.text or '').strip()
	if text.lower() == '/cancel':
		await state.clear()
		await message.answer(build_models_message(), reply_markup=admin_kb.models_keyboard)
		return

	if not text or any(ch.isspace() for ch in text):
		await message.answer('Некорректный ID модели. Отправьте модель одним словом без пробелов.')
		return

	data = await state.get_data()
	field = data.get('model_field')
	await state.clear()
	if field == 'primary':
		await update_model_settings(primary_model=text)
	elif field == 'secondary':
		await update_model_settings(secondary_model=text)
	else:
		await message.answer('Не удалось определить, какую модель менять. Попробуйте снова.')
		return

	await message.answer(
		f'Модель сохранена: `{text}`\n\n' + build_models_message(),
		reply_markup=admin_kb.models_keyboard,
	)


@admin_router.message(StateFilter(fsm.AdminStates.waiting_for_broadcast))
async def broadcast_handler(message: Message, state: FSMContext, bot: Bot):
	if message.from_user is None or not await is_bot_admin(message.from_user.id):
		return
	if message.text is None or not message.text.strip():
		await message.answer('Нужен текст сообщения или /cancel для отмены.')
		return
	if message.text.strip().lower() == '/cancel':
		await state.clear()
		await message.answer('Рассылка отменена.', reply_markup=admin_kb.main_keyboard)
		return

	users = await user_rep.get_all()
	sent = 0
	failed = 0
	for user in users:
		try:
			await bot.copy_message(
				chat_id=user.tg_id,
				from_chat_id=message.chat.id,
				message_id=message.message_id,
			)
			sent += 1
		except TelegramAPIError:
			failed += 1
		await asyncio.sleep(0.05)

	await state.clear()
	await message.answer(
		f'Рассылка завершена. Доставлено: {sent}. Недоступно: {failed}.',
		reply_markup=admin_kb.main_keyboard,
	)
