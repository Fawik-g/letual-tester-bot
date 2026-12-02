"""Админ-панель: магазины, тестеры, персонал, кураторы/аналитики, инвайт-коды, QR, статистика."""
import secrets

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BufferedInputFile, CallbackQuery, Message, MessageOriginUser
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
import keyboards as kb
import services.qr as qr
import services.reports as reports
import services.users as users
from config import admin_ids
from constants import COMPLAINT_STATUS
from services.users import (ROLE_ADMIN, ROLE_ANALYST, ROLE_CONSULTANT,
                            ROLE_CURATOR, ROLE_CUSTOMER, ROLE_SENIOR)
from utils import smart_edit

router = Router()

INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class StoreAdd(StatesGroup):
    name = State()
    address = State()


class TesterAdd(StatesGroup):
    brand = State()
    product = State()
    location = State()


class CsvImport(StatesGroup):
    waiting = State()


class PersonForward(StatesGroup):
    """Назначение роли по пересланному сообщению или Telegram ID."""
    waiting = State()


def forward_origin_user(message: Message):
    """Автор пересланного сообщения, если Telegram его не скрыл."""
    origin = getattr(message, "forward_origin", None)
    if isinstance(origin, MessageOriginUser):
        return origin.user
    return None


# ---------------------------------------------------------------- гварды

async def _require_admin(event) -> bool:
    user = await users.get(event.from_user.id)
    if not users.is_admin(user, event.from_user.id):
        if isinstance(event, CallbackQuery):
            await event.answer("Только для администраторов", show_alert=True)
        return False
    return True


async def _require_stats_viewer(event) -> bool:
    """Статистика: админ, куратор, аналитик."""
    user = await users.get(event.from_user.id)
    ok = users.is_admin(user, event.from_user.id) or users.role(user) in (ROLE_CURATOR, ROLE_ANALYST)
    if not ok and isinstance(event, CallbackQuery):
        await event.answer("Статистика: админ, куратор или аналитик", show_alert=True)
    return ok


# ---------------------------------------------------------------- вход

@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext):
    if not await _require_admin(message):
        return
    await state.clear()
    await message.answer("🛠 Админ-панель", reply_markup=kb.admin_panel())


@router.callback_query(F.data == "menu:admin")
async def menu_admin(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    await state.clear()
    await cb.message.answer("🛠 Админ-панель", reply_markup=kb.admin_panel())
    await cb.answer()


# ---------------------------------------------------------------- магазины

@router.callback_query(F.data == "adm:stores")
async def adm_stores(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await render_stores(cb.message)
    await cb.answer()


async def render_stores(message) -> None:
    stores = await db.fetchall(
        """SELECT s.*, (SELECT COUNT(*) FROM testers WHERE store_id = s.id AND is_active = 1) AS testers
           FROM stores s ORDER BY s.name"""
    )
    b = InlineKeyboardBuilder()
    for s in stores:
        b.button(text=f"🏬 {s['name']} ({s['testers']} тестеров)", callback_data=f"stv:{s['id']}")
    b.button(text="➕ Добавить магазин", callback_data="adm:store_add")
    b.button(text="⬅️ К панели", callback_data="menu:admin")
    b.adjust(1)
    await smart_edit(message, "🏬 Магазины:" if stores else "Магазинов пока нет.",
                     b.as_markup())


@router.callback_query(F.data == "adm:store_add")
async def adm_store_add(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    await state.set_state(StoreAdd.name)
    await smart_edit(cb.message, "Введите название магазина (например: Лэтуаль — ТЦ «Атриум»):",
                     kb.prompt_buttons(None, "st:add:cancel"))
    await cb.answer()


@router.message(StoreAdd.name, F.text)
async def store_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip()[:200])
    await state.set_state(StoreAdd.address)
    await message.answer("Введите адрес магазина (или «-», чтобы пропустить):",
                         reply_markup=kb.prompt_buttons(None, "st:add:cancel"))


@router.callback_query(StateFilter(StoreAdd.name, StoreAdd.address), F.data == "st:add:cancel")
async def store_add_cancel(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await render_stores(cb.message)
    await cb.answer("Отменено")


@router.message(StoreAdd.address, F.text)
async def store_address(message: Message, state: FSMContext):
    data = await state.get_data()
    address = "" if message.text.strip() == "-" else message.text.strip()[:300]
    store_id = await db.execute(
        "INSERT INTO stores (name, address) VALUES (?, ?)", (data["name"], address)
    )
    await state.clear()
    await show_store(message, store_id)


@router.callback_query(F.data.startswith("stv:"))
async def store_view(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await show_store(cb.message, int(cb.data.rsplit(":", 1)[1]))
    await cb.answer()


async def show_store(message: Message, store_id: int) -> None:
    store = await db.fetchone("SELECT * FROM stores WHERE id = ?", (store_id,))
    if not store:
        await message.answer("Магазин не найден.")
        return
    testers = await db.fetchone(
        "SELECT COUNT(*) AS n FROM testers WHERE store_id = ? AND is_active = 1", (store_id,)
    )
    consultants = await users.store_consultants(store_id)
    seniors = await users.store_seniors(store_id)
    text = [
        f"🏬 {store['name']}",
        f"📍 {store['address'] or '—'}",
        f"🧪 Активных тестеров: {testers['n']}",
        f"🧑‍💼 Консультанты: "
        + (", ".join(c["full_name"] for c in consultants) if consultants else "нет"),
        f"⭐️ Старшие: "
        + (", ".join(s["full_name"] for s in seniors) if seniors else "нет"),
    ]
    b = InlineKeyboardBuilder()
    b.button(text="🧪 Тестеры", callback_data=f"tst:list:{store_id}")
    b.button(text="➕ Добавить тестер", callback_data=f"tst:add:{store_id}")
    b.button(text="📥 Импорт тестеров списком", callback_data=f"tst:csv:{store_id}")
    b.button(text="👥 Персонал магазина", callback_data=f"emp:s:{store_id}")
    b.button(text="🖨 QR-коды магазина", callback_data=f"qr:s:{store_id}")
    b.button(text="⬅️ К магазинам", callback_data="adm:stores")
    b.adjust(1)
    await smart_edit(message, "\n".join(text), b.as_markup())


# ---------------------------------------------------------------- тестеры

@router.callback_query(F.data.startswith("tst:list:"))
async def tst_list(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await render_testers(cb.message, int(cb.data.rsplit(":", 1)[1]))
    await cb.answer()


async def render_testers(message: Message, store_id: int) -> None:
    testers = await db.fetchall(
        "SELECT * FROM testers WHERE store_id = ? ORDER BY brand, product", (store_id,)
    )
    b = InlineKeyboardBuilder()
    for t in testers:
        mark = "🟢" if t["is_active"] else "⚪️"
        label = f"{mark} {t['brand']} {t['product']} ({t['code']})"
        b.button(text=label[:60], callback_data=f"tst:tgl:{t['id']}")
    b.button(text="⬅️ К магазину", callback_data=f"stv:{store_id}")
    b.adjust(1)
    await smart_edit(
        message,
        "🧪 Тестеры (нажмите, чтобы включить/выключить):",
        b.as_markup(),
    )


@router.callback_query(F.data.startswith("tst:tgl:"))
async def tst_toggle(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    tester_id = int(cb.data.rsplit(":", 1)[1])
    await db.execute(
        "UPDATE testers SET is_active = 1 - is_active WHERE id = ?", (tester_id,)
    )
    row = await db.fetchone("SELECT store_id FROM testers WHERE id = ?", (tester_id,))
    if row:
        await render_testers(cb.message, row["store_id"])
    await cb.answer("Статус переключён")


@router.callback_query(F.data.startswith("tst:add:"))
async def tst_add(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    await state.set_state(TesterAdd.brand)
    await state.update_data(store_id=int(cb.data.rsplit(":", 1)[1]))
    await smart_edit(cb.message, "Бренд тестера (например: Lancôme):",
                     kb.prompt_buttons(None, "tst:cancel"))
    await cb.answer()


@router.callback_query(StateFilter(TesterAdd.brand, TesterAdd.product, TesterAdd.location),
                       F.data == "tst:cancel")
async def tst_cancel(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    store_id = data.get("store_id")
    if store_id:
        await show_store(cb.message, store_id)
    else:
        await render_stores(cb.message)
    await cb.answer("Отменено")


@router.message(TesterAdd.brand, F.text)
async def tester_brand(message: Message, state: FSMContext):
    await state.update_data(brand=message.text.strip()[:100])
    await state.set_state(TesterAdd.product)
    await message.answer("Название продукта (например: La Vie Est Belle, 50 мл) или «-»:",
                         reply_markup=kb.prompt_buttons(None, "tst:cancel"))


@router.message(TesterAdd.product, F.text)
async def tester_product(message: Message, state: FSMContext):
    product = "" if message.text.strip() == "-" else message.text.strip()[:150]
    await state.update_data(product=product)
    await state.set_state(TesterAdd.location)
    await message.answer("Где стоит тестер (например: полка 3, люкс-зона) или «-»:",
                         reply_markup=kb.prompt_buttons(None, "tst:cancel"))


@router.message(TesterAdd.location, F.text)
async def tester_location(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    location = "" if message.text.strip() == "-" else message.text.strip()[:150]
    code = await gen_unique_code()
    tester_id = await db.execute(
        "INSERT INTO testers (store_id, code, brand, product, location) VALUES (?, ?, ?, ?, ?)",
        (data["store_id"], code, data["brand"], data["product"], location),
    )
    await state.clear()
    username = (await bot.me()).username
    await message.answer(
        f"✅ Тестер добавлен (№{tester_id}).\n"
        f"🧪 {data['brand']} — {data['product'] or '—'}\n"
        f"Код: {code}\n"
        f"Ссылка для QR: https://t.me/{username}?start=c-{code}\n\n"
        f"QR-коды для печати — в карточке магазина.",
        reply_markup=kb.prompt_buttons(f"tst:add:{data['store_id']}", "tst:cancel",
                                       "➕ Добавить ещё тестер"),
    )


async def gen_unique_code(n: int = 6) -> str:
    while True:
        code = qr.gen_tester_code(n)
        if not await db.fetchone("SELECT id FROM testers WHERE code = ?", (code,)):
            return code


@router.callback_query(F.data.startswith("tst:csv:"))
async def tst_csv(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    await state.set_state(CsvImport.waiting)
    await state.update_data(store_id=int(cb.data.rsplit(":", 1)[1]))
    await smart_edit(
        cb.message,
        "📥 Импорт тестеров.\n\n"
        "Отправьте сообщение, в каждой строке один тестер в формате:\n"
        "Бренд;Продукт;Место\n\n"
        "Пример:\n"
        "Dior;J'adore, 50мл;Полка 3, люкс\n"
        "Chanel;Bleu de Chanel;Прикассовая зона\n\n"
        "Продукт и место можно опустить: Dior;;;Полка 1",
        kb.prompt_buttons(None, "csv:cancel"),
    )
    await cb.answer()


@router.callback_query(StateFilter(CsvImport.waiting), F.data == "csv:cancel")
async def csv_cancel(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    store_id = data.get("store_id")
    if store_id:
        await show_store(cb.message, store_id)
    else:
        await render_stores(cb.message)
    await cb.answer("Отменено")


@router.message(CsvImport.waiting, F.text)
async def csv_import(message: Message, state: FSMContext):
    data = await state.get_data()
    store_id = data["store_id"]
    created, skipped = 0, 0
    for line in message.text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in line.replace("\t", ";").split(";")]
        brand = parts[0][:100] if parts else ""
        if not brand:
            skipped += 1
            continue
        product = parts[1][:150] if len(parts) > 1 else ""
        location = parts[2][:150] if len(parts) > 2 else ""
        code = await gen_unique_code()
        await db.execute(
            "INSERT INTO testers (store_id, code, brand, product, location) VALUES (?, ?, ?, ?, ?)",
            (store_id, code, brand, product, location),
        )
        created += 1
    await state.clear()
    await message.answer(f"✅ Импортировано тестеров: {created}"
                         + (f", пропущено строк: {skipped}" if skipped else ""))


# ---------------------------------------------------------------- персонал магазина

@router.callback_query(F.data.startswith("emp:s:"))
async def emp_show(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await render_personnel(cb.message, int(cb.data.rsplit(":", 1)[1]))
    await cb.answer()


async def render_personnel(message: Message, store_id: int) -> None:
    store = await db.fetchone("SELECT * FROM stores WHERE id = ?", (store_id,))
    consultants = await users.store_consultants(store_id)
    seniors = await users.store_seniors(store_id)

    lines = [f"👥 Персонал «{store['name']}»:"]
    b = InlineKeyboardBuilder()
    if seniors:
        lines.append("⭐️ Старшие:")
        for s in seniors:
            who = s["full_name"] + (f" (@{s['username']})" if s["username"] else "")
            lines.append(f"   • {who}")
            b.button(text=f"🚫 Снять старшего: {s['full_name']}", callback_data=f"emp:rm:{s['tg_id']}")
    if consultants:
        lines.append("🧑‍💼 Консультанты:")
        for c in consultants:
            who = c["full_name"] + (f" (@{c['username']})" if c["username"] else "")
            lines.append(f"   • {who}")
            b.button(text=f"🚫 Убрать {c['full_name']}", callback_data=f"emp:rm:{c['tg_id']}")
    if not seniors and not consultants:
        lines.append("Пока никого — добавьте первым.")

    b.button(text="🧑‍💼 ➕ Консультант", callback_data=f"emp:addc:{store_id}")
    b.button(text="⭐️ ➕ Старший", callback_data=f"emp:adds:{store_id}")
    b.button(text="⬅️ К магазину", callback_data=f"stv:{store_id}")
    b.adjust(1)
    await smart_edit(message, "\n".join(lines), b.as_markup())


@router.callback_query(F.data.startswith("emp:rm:"))
async def emp_remove(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    tg_id = int(cb.data.rsplit(":", 1)[1])
    target = await users.get(tg_id)
    if not target or target["role"] not in (ROLE_CONSULTANT, ROLE_SENIOR):
        return await cb.answer("Уже не в персонале")
    store_id = target["store_id"]
    await users.demote_to_customer(tg_id)
    if store_id:
        await render_personnel(cb.message, store_id)
    await cb.answer(f"Снят: {target['full_name']}")


@router.callback_query(F.data.startswith("emp:addc:"))
async def emp_add_consultant(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    store_id = int(cb.data.rsplit(":", 1)[1])
    b = InlineKeyboardBuilder()
    b.button(text="🎫 Инвайт-код (для передачи на месте)", callback_data=f"inv:s:{store_id}")
    b.button(text="📤 Переслать сообщение консультанта", callback_data=f"emp:fwd:{store_id}:{ROLE_CONSULTANT}")
    b.button(text="⬅️ Назад", callback_data=f"emp:s:{store_id}")
    b.adjust(1)
    await cb.message.answer(
        "🧑‍💼 Добавление консультанта:\n\n"
        "🎫 Инвайт-код — сгенерируйте код и передайте человеку (ссылка + код).\n"
        "📤 Переслать сообщение — перешлите сюда любое сообщение от человека, "
        "бот определит автора сам. Попросите человека сначала нажать /start у бота.",
        reply_markup=b.as_markup(),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("emp:adds:"))
async def emp_add_senior(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    store_id = int(cb.data.rsplit(":", 1)[1])
    await state.set_state(PersonForward.waiting)
    await state.update_data(store_id=store_id, role=ROLE_SENIOR)
    await smart_edit(
        cb.message,
        "⭐️ Назначение старшего магазина.\n\n"
        "📤 Перешлите сообщение от человека (или пришлите его Telegram ID цифрами).",
        kb.prompt_buttons(None, "pf:cancel"),
    )
    await cb.answer()


@router.callback_query(StateFilter(PersonForward.waiting), F.data == "pf:cancel")
async def pf_cancel(cb: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    await state.clear()
    role, store_id = data.get("role"), data.get("store_id")
    if role in (ROLE_CONSULTANT, ROLE_SENIOR) and store_id:
        await render_personnel(cb.message, store_id)
    elif role == ROLE_ADMIN:
        await render_admins(cb.message)
    else:
        await adm_globals_render(cb.message)
    await cb.answer("Отменено")


# ---------------------------------------------------------------- глобальные роли

@router.callback_query(F.data == "adm:globals")
async def adm_globals(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    curators = await users.curators()
    analysts = await users.analysts()

    lines = ["🎖 Кураторы и аналитики сети:"]
    b = InlineKeyboardBuilder()
    if curators:
        lines.append("🎖 Кураторы (отчёты, бюджет бонусов):")
        for u in curators:
            who = u["full_name"] + (f" (@{u['username']})" if u["username"] else "")
            lines.append(f"   • {who}")
            b.button(text=f"🚫 Снять куратора: {u['full_name']}", callback_data=f"glob:rm:{u['tg_id']}")
    if analysts:
        lines.append("📈 Аналитики (только чтение):")
        for u in analysts:
            who = u["full_name"] + (f" (@{u['username']})" if u["username"] else "")
            lines.append(f"   • {who}")
            b.button(text=f"🚫 Снять аналитика: {u['full_name']}", callback_data=f"glob:rm:{u['tg_id']}")
    if not curators and not analysts:
        lines.append("Пока никого — добавьте первым.")

    b.button(text="🎖 ➕ Куратор", callback_data="glob:add:curator")
    b.button(text="📈 ➕ Аналитик", callback_data="glob:add:analyst")
    b.button(text="⬅️ К панели", callback_data="menu:admin")
    b.adjust(1)
    await smart_edit(cb.message, "\n".join(lines), b.as_markup())
    await cb.answer()


@router.callback_query(F.data.startswith("glob:rm:"))
async def glob_remove(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    tg_id = int(cb.data.rsplit(":", 1)[1])
    target = await users.get(tg_id)
    if not target or target["role"] not in (ROLE_CURATOR, ROLE_ANALYST):
        return await cb.answer("Роль уже снята")
    await users.demote_to_customer(tg_id)
    await adm_globals_render(cb.message)
    await cb.answer(f"Снята роль: {target['full_name']}")


async def adm_globals_render(message: Message) -> None:
    curators = await users.curators()
    analysts = await users.analysts()
    lines = ["🎖 Кураторы: " + (", ".join(u["full_name"] for u in curators) or "нет")]
    lines.append("📈 Аналитики: " + (", ".join(u["full_name"] for u in analysts) or "нет"))
    await message.answer("\n".join(lines))


@router.callback_query(F.data.startswith("glob:add:"))
async def glob_add(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    role = cb.data.rsplit(":", 1)[1]
    await state.set_state(PersonForward.waiting)
    await state.update_data(role=role, store_id=None)
    title = "куратора сети" if role == ROLE_CURATOR else "аналитика"
    await smart_edit(
        cb.message,
        f"📤 Назначение {title}.\n\n"
        "Перешлите сообщение от человека (или пришлите его Telegram ID цифрами).",
        kb.prompt_buttons(None, "pf:cancel"),
    )
    await cb.answer()


# ---------------------------------------------------------------- админы

@router.callback_query(F.data == "adm:admins")
async def adm_admins(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await render_admins(cb.message)
    await cb.answer()


async def render_admins(message: Message) -> None:
    env_ids = set(admin_ids())
    admins = await users.db_admins()
    known = {a["tg_id"] for a in admins}

    lines = ["👑 Админы (технические):"]
    b = InlineKeyboardBuilder()
    for a in admins:
        who = a["full_name"] + (f" (@{a['username']})" if a["username"] else "")
        if a["tg_id"] in env_ids:
            lines.append(f"• {who} — 🔒 задан в .env")
        else:
            lines.append(f"• {who}")
            b.button(text=f"🚫 Убрать {a['full_name']}", callback_data=f"adm:rmadmin:{a['tg_id']}")
    for tg_id in env_ids - known:
        lines.append(f"• ID {tg_id} — 🔒 из .env (ещё не открывал бота)")

    b.button(text="➕ Добавить админа", callback_data="adm:addadmin")
    b.button(text="⬅️ К панели", callback_data="menu:admin")
    b.adjust(1)
    await smart_edit(message, "\n".join(lines), b.as_markup())


@router.callback_query(F.data.startswith("adm:rmadmin:"))
async def adm_rmadmin(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    tg_id = int(cb.data.rsplit(":", 1)[1])
    if tg_id in admin_ids():
        return await cb.answer("Этот админ задан в .env — уберите его там", show_alert=True)
    if tg_id == cb.from_user.id:
        return await cb.answer("Нельзя снять права с себя", show_alert=True)
    target = await users.get(tg_id)
    if not target or target["role"] != ROLE_ADMIN:
        return await cb.answer("Он уже не админ")
    await users.demote_to_customer(tg_id)
    await render_admins(cb.message)
    await cb.answer(f"Снят: {target['full_name']}")


@router.callback_query(F.data == "adm:addadmin")
async def adm_addadmin(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    await state.set_state(PersonForward.waiting)
    await state.update_data(role=ROLE_ADMIN, store_id=None)
    await smart_edit(
        cb.message,
        "📤 Назначение админа.\n\n"
        "Перешлите сообщение от человека (или пришлите его Telegram ID цифрами).",
        kb.prompt_buttons(None, "pf:cancel"),
    )
    await cb.answer()


# ---------------------------------------------------------------- назначение по пересылке/ID

@router.callback_query(F.data.startswith("emp:fwd:"))
async def emp_fwd_start(cb: CallbackQuery, state: FSMContext):
    if not await _require_admin(cb):
        return
    _, _, store_id, role = cb.data.split(":")
    await state.set_state(PersonForward.waiting)
    await state.update_data(store_id=int(store_id), role=role)
    title = "консультанта" if role == ROLE_CONSULTANT else "старшего магазина"
    await smart_edit(
        cb.message,
        f"📤 Назначение {title}.\n\n"
        "Перешлите сообщение от человека (или пришлите его Telegram ID цифрами).",
        kb.prompt_buttons(None, "pf:cancel"),
    )
    await cb.answer()


@router.message(PersonForward.waiting)
async def person_forward(message: Message, state: FSMContext):
    data = await state.get_data()
    role = data.get("role")
    store_id = data.get("store_id")
    if not role:
        await state.clear()
        return

    origin = forward_origin_user(message)
    text = (message.text or "").strip()
    if origin:
        tg_id, name, username = origin.id, origin.full_name, origin.username
    elif text.isdigit() and 3 <= len(text) <= 15:
        tg_id, name, username = int(text), "", None
    else:
        return await message.answer(
            "Автор пересылки скрыт настройками приватности Telegram.\n"
            "Пришлите Telegram ID цифрами (узнать: @userinfobot)."
        )

    existing = await users.get(tg_id)
    if existing and existing["role"] == ROLE_ADMIN and role != ROLE_ADMIN:
        return await message.answer("Этот человек админ — менять его роль здесь не нужно.")

    await users.promote(tg_id, role, store_id, name, username)
    await state.clear()

    role_title = {
        ROLE_CONSULTANT: "консультант",
        ROLE_SENIOR: "старший магазина",
        ROLE_CURATOR: "куратор сети",
        ROLE_ANALYST: "аналитик",
        ROLE_ADMIN: "админ",
    }[role]
    who = name or (existing or {}).get("full_name") or f"ID {tg_id}"
    extra = ""
    if role in (ROLE_CONSULTANT, ROLE_SENIOR) and store_id:
        store = await db.fetchone("SELECT name FROM stores WHERE id = ?", (store_id,))
        extra = f" магазина «{store['name']}»"
    await message.answer(
        f"✅ {who} — {role_title}{extra}.\n"
        "Попросите его открыть бота и нажать /start — меню появится автоматически."
    )


# ---------------------------------------------------------------- инвайт-коды

@router.callback_query(F.data.startswith("inv:s:"))
async def inv_show(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    store_id = int(cb.data.rsplit(":", 1)[1])
    invites = await db.fetchall(
        "SELECT * FROM invite_codes WHERE store_id = ? AND is_active = 1 ORDER BY id DESC",
        (store_id,),
    )
    b = InlineKeyboardBuilder()
    for i in invites:
        b.button(text=f"🚫 Отключить {i['code']}", callback_data=f"inv:off:{i['id']}")
    b.button(text="➕ Новый код", callback_data=f"inv:new:{store_id}")
    b.button(text="⬅️ К магазину", callback_data=f"stv:{store_id}")
    b.adjust(1)
    codes = "\n".join(f"• {i['code']}" for i in invites) or "Активных кодов нет."
    await smart_edit(
        cb.message,
        f"🎫 Инвайт-коды магазина (вход для консультантов).\n\n{codes}\n\n"
        "Человек вводит код в боте по команде /staff и становится консультантом магазина.",
        b.as_markup(),
    )
    await cb.answer()


@router.callback_query(F.data.startswith("inv:new:"))
async def inv_new(cb: CallbackQuery, bot: Bot):
    if not await _require_admin(cb):
        return
    store_id = int(cb.data.rsplit(":", 1)[1])
    code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(8))
    await db.execute("INSERT INTO invite_codes (code, store_id) VALUES (?, ?)", (code, store_id))
    username = (await bot.me()).username
    await cb.message.answer(
        f"🎫 Новый код: {code}\n\n"
        f"Передайте консультанту ссылку и код:\n"
        f"1) Открыть бота: https://t.me/{username}?start=staff\n"
        f"2) Ввести код: {code}"
    )
    await cb.answer()


@router.callback_query(F.data.startswith("inv:off:"))
async def inv_off(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    await db.execute("UPDATE invite_codes SET is_active = 0 WHERE id = ?",
                     (int(cb.data.rsplit(":", 1)[1]),))
    await cb.answer("Код отключён")


# ---------------------------------------------------------------- QR

@router.callback_query(F.data.startswith("qr:s:"))
async def qr_store(cb: CallbackQuery):
    if not await _require_admin(cb):
        return
    store_id = int(cb.data.rsplit(":", 1)[1])
    store = await db.fetchone("SELECT * FROM stores WHERE id = ?", (store_id,))
    testers = await db.fetchall(
        "SELECT * FROM testers WHERE store_id = ? AND is_active = 1 ORDER BY brand, product",
        (store_id,),
    )
    if not testers:
        return await cb.answer("Сначала добавьте тестеры в этот магазин", show_alert=True)
    username = (await cb.bot.me()).username
    stem = qr.file_stem(store)
    zip_bytes = qr.store_zip(store, testers, username)
    html_bytes = qr.printable_html(store, testers, username).encode("utf-8")
    await cb.message.answer_document(
        BufferedInputFile(zip_bytes, filename=f"{stem}.zip"),
        caption=f"🖨 QR-коды: {len(testers)} шт. (PNG + labels.txt со ссылками)",
    )
    await cb.message.answer_document(
        BufferedInputFile(html_bytes, filename=f"{stem}.html"),
        caption="📄 Печатный лист: откройте в браузере и распечатайте (Ctrl+P). "
                "Карточки вырежьте и положите рядом с тестерами.",
    )
    await cb.answer()


# ---------------------------------------------------------------- статистика

@router.callback_query(F.data == "adm:stats")
async def adm_stats(cb: CallbackQuery):
    if not await _require_stats_viewer(cb):
        return
    await smart_edit(cb.message, await reports.weekly_report() + "\n\n" + await build_stats())
    await cb.answer()


async def build_stats() -> str:
    checkup_rows = await db.fetchall(
        """SELECT s.name, COUNT(*) AS n
           FROM checkups ck JOIN stores s ON s.id = ck.store_id
           WHERE ck.day >= date('now', 'localtime', '-7 days')
           GROUP BY s.id ORDER BY n DESC"""
    )
    lines = [f"Обходы за 7 дней: {sum(r['n'] for r in checkup_rows)}"]
    for r in checkup_rows:
        lines.append(f"• {r['name']}: {r['n']}")

    today = await db.fetchall(
        """SELECT DISTINCT s.name FROM checkups ck
           JOIN stores s ON s.id = ck.store_id
           WHERE ck.day = date('now', 'localtime')"""
    )
    done = {r["name"] for r in today}
    stores = await db.fetchall("SELECT name FROM stores ORDER BY name")
    marks = ", ".join(f"{'✅' if s['name'] in done else '❌'} {s['name']}" for s in stores)
    lines += ["", f"Обход сегодня: {marks or '—'}"]

    by_status = await db.fetchall(
        "SELECT status, COUNT(*) AS n FROM complaints GROUP BY status"
    )
    if by_status:
        lines += ["", "Все жалобы (за всё время): " + ", ".join(
            f"{COMPLAINT_STATUS.get(r['status'], r['status'])}: {r['n']}" for r in by_status
        )]
    return "\n".join(lines)
