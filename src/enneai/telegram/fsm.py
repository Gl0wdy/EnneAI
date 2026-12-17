from aiogram.fsm.state import State, StatesGroup

class CommandStates(StatesGroup):
    waiting_for_instructions = State()
    waiting_for_clear = State()
    waiting_for_key = State()
    waiting_for_model = State()

class AdminStates(StatesGroup):
    waiting_for_broadcast = State()
    waiting_for_model = State()
    waiting_for_admin_id = State()
    waiting_for_premium = State()


class TypologyStates(StatesGroup):
    waiting_for_name = State()
    waiting_for_description = State()
    waiting_for_mode = State()
    waiting_for_files = State()
    waiting_for_edit_name = State()
    waiting_for_edit_description = State()


class ProfileStates(StatesGroup):
    waiting_for_confirmation = State()
    waiting_for_username = State()
    waiting_for_typologies = State()
    in_progress = State()