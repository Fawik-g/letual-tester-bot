"""Инлайн-клавиатуры бота."""
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from constants import ISSUE_TYPES, ISSUE_LABELS, PROBLEM_TYPES, PROBLEM_LABELS

ACTION_LABELS = {
    "take": "⏳ Взять в работу",
    "resolve": "✅ Решено",
    "reject": "🚫 Отклонить (ложная)",
    "confirm": "💸 Подтвердить выплату",
    "paid": "💰 Выплачено",
}


def _b() -> InlineKeyboardBuilder:
    return InlineKeyboardBuilder()


# ---------------------------------------------------------------- покупатель

def customer_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="🎁 Мои бонусы", callback_data="cust:points")
    b.adjust(1)
    return b.as_markup()


# ---------------------------------------------------------------- меню ролей

def consultant_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="🚶 Начать обход", callback_data="menu:checkup")
    b.button(text="📥 Жалобы магазина", callback_data="menu:complaints")
    b.adjust(1)
    return b.as_markup()


def senior_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="🚶 Проверка тестеров", callback_data="menu:checkup")
    b.button(text="📥 Жалобы магазина", callback_data="menu:complaints")
    b.button(text="💸 Выплаты", callback_data="menu:payouts")
    b.adjust(1)
    return b.as_markup()


def curator_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="📊 Недельный отчёт", callback_data="menu:report")
    b.button(text="💸 Выплаты", callback_data="menu:payouts")
    b.button(text="📥 Жалобы", callback_data="menu:complaints")
    b.adjust(1)
    return b.as_markup()


def analyst_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="📊 Статистика", callback_data="adm:stats")
    b.button(text="📥 Жалобы (просмотр)", callback_data="menu:complaints")
    b.adjust(1)
    return b.as_markup()


def admin_menu() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="🛠 Админ-панель", callback_data="menu:admin")
    b.adjust(1)
    return b.as_markup()


def admin_panel() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="🏬 Магазины", callback_data="adm:stores")
    b.button(text="🎖 Кураторы и аналитики", callback_data="adm:globals")
    b.button(text="👑 Админы", callback_data="adm:admins")
    b.button(text="📊 Статистика", callback_data="adm:stats")
    b.button(text="⬅️ В меню", callback_data="menu:home")
    b.adjust(1)
    return b.as_markup()


# ---------------------------------------------------------------- жалоба покупателя

def issue_buttons() -> InlineKeyboardMarkup:
    b = _b()
    for it in ISSUE_TYPES:
        b.button(text=ISSUE_LABELS[it], callback_data=f"cm:issue:{it}")
    b.adjust(1)
    return b.as_markup()


def skip_button(text: str, callback_data: str) -> InlineKeyboardMarkup:
    b = _b()
    b.button(text=text, callback_data=callback_data)
    return b.as_markup()


def confirm_buttons() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="✅ Отправить", callback_data="cm:submit")
    b.button(text="❌ Отмена", callback_data="cm:cancel")
    b.adjust(2)
    return b.as_markup()


# ---------------------------------------------------------------- обход

def checkup_buttons() -> InlineKeyboardMarkup:
    b = _b()
    b.button(text="✅ ОК", callback_data="chk:ans:ok")
    b.button(text="🔄 Заменён", callback_data="chk:ans:replaced")
    b.button(text="⚠️ Проблема", callback_data="chk:ans:bad")
    b.button(text="⏭ Пропустить", callback_data="chk:ans:skip")
    b.adjust(2, 1, 1)
    b.button(text="⏹ Завершить обход", callback_data="chk:stop")
    return b.as_markup()


def problem_buttons() -> InlineKeyboardMarkup:
    b = _b()
    for p in PROBLEM_TYPES:
        b.button(text=PROBLEM_LABELS[p], callback_data=f"chk:bad:{p}")
    b.adjust(1)
    b.button(text="⬅️ Назад", callback_data="chk:back")
    return b.as_markup()


# ---------------------------------------------------------------- действия с жалобой

def complaint_actions(complaint_id: int, perms: set[str]) -> InlineKeyboardMarkup | None:
    """Кнопки строго по набору разрешений (см. services.complaints.action_perms)."""
    if not perms:
        return None
    b = _b()
    for action in ("take", "resolve", "reject", "confirm", "paid"):
        if action in perms:
            b.button(text=ACTION_LABELS[action], callback_data=f"cmp:{action}:{complaint_id}")
    b.adjust(1)
    return b.as_markup()


def complaint_list_buttons(items: list[dict], with_store: bool = False,
                           home: bool = True, src: str = "c") -> InlineKeyboardMarkup | None:
    """Кнопки-строки списка: тап открывает полную карточку жалобы.
    src — откуда открыт список (c=жалобы, p=выплаты), для кнопки «Назад» в карточке."""
    b = _b()
    for c in items:
        label = f"№{c['id']} · {c['brand']}"
        if c.get("product"):
            label += f" {c['product']}"
        if with_store and c.get("store_name"):
            label += f" · {c['store_name']}"
        b.button(text=label[:60], callback_data=f"cmp:view:{c['id']}:{src}")
    if b.buttons and home:
        b.button(text="⬅️ В меню", callback_data="menu:home")
    b.adjust(1)
    return b.as_markup() if b.buttons else None


def home_markup(text: str = "⬅️ В меню") -> InlineKeyboardMarkup:
    return skip_button(text, "menu:home")


def add_back(markup: InlineKeyboardMarkup | None, callback: str,
             text: str = "⬅️ Назад") -> InlineKeyboardMarkup:
    """Добавить кнопку «назад» в конец существующей клавиатуры."""
    b = _b()
    if markup:
        for row in markup.inline_keyboard:
            for btn in row:
                b.button(text=btn.text, callback_data=btn.callback_data)
    b.button(text=text, callback_data=callback)
    b.adjust(1)
    return b.as_markup()


def prompt_buttons(skip_callback: str | None, cancel_callback: str,
                   skip_text: str = "Пропустить ➡️") -> InlineKeyboardMarkup:
    """Кнопки для вопросов бота: «пропустить» (опционально) + «отмена»."""
    b = _b()
    if skip_callback:
        b.button(text=skip_text, callback_data=skip_callback)
    b.button(text="❌ Отмена", callback_data=cancel_callback)
    b.adjust(1)
    return b.as_markup()
