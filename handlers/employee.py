"""Обход тестеров, работа с жалобами: консультант, старший, куратор, аналитик."""
from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
import keyboards as kb
import notifier
import services.checkups as checkups
import services.complaints as complaints
import services.reports as reports
import services.users as users
from constants import (BONUS_AMOUNT, CHECK_LABELS, COMPLAINT_VIEW_ROLES,
                       CHECKUP_ROLES, ISSUE_LABELS)
from services.users import ROLE_ANALYST, ROLE_CURATOR, ROLE_SENIOR
from utils import smart_edit

router = Router()

_LIST_EMOJI = {"new": "🆕", "in_progress": "⏳", "resolved": "✅", "rejected": "🚫"}


def _short_line(c: dict, with_store: bool = False) -> str:
    """Компактная строка списка: №12 · Dior J'adore · 🕳 Пустой · 🆕 14:30."""
    when = (c.get("resolved_at") or c.get("created_at") or "")[11:16]
    parts = [f"№{c['id']}", f"{c['brand']} {c['product'] or ''}".strip(),
             ISSUE_LABELS.get(c["issue_type"], c["issue_type"]),
             f"{_LIST_EMOJI.get(c['status'], '')} {when}".strip()]
    if with_store and c.get("store_name"):
        parts.append(c["store_name"])
    return " · ".join(parts)


class CheckupWalk(StatesGroup):
    walking = State()


class ResolveNote(StatesGroup):
    note = State()


class RejectNote(StatesGroup):
    note = State()


# ---------------------------------------------------------------- гварды

async def user_or_none(event) -> dict | None:
    user = await users.get(event.from_user.id)
    return user if user else None


def in_roles(user: dict | None, roles: tuple[str, ...]) -> bool:
    return bool(user) and user["role"] in roles


def _can_touch_store(user: dict, complaint: dict) -> bool:
    """Куратор работает со всеми магазинами, остальные — со своим."""
    return user["role"] == ROLE_CURATOR or user["store_id"] == complaint["store_id"]


async def markup_for(user: dict, c: dict):
    perms = complaints.action_perms(user, c)
    return kb.complaint_actions(c["id"], perms)


# ---------------------------------------------------------------- меню

@router.callback_query(F.data == "menu:checkup")
async def menu_checkup(cb: CallbackQuery, state: FSMContext):
    user = await user_or_none(cb)
    if not in_roles(user, CHECKUP_ROLES):
        return await cb.answer("Обход доступен консультантам и старшим магазина", show_alert=True)
    await state.clear()
    return await begin_checkup(cb, state, user["store_id"])


@router.callback_query(F.data == "menu:complaints")
async def menu_complaints(cb: CallbackQuery, state: FSMContext):
    user = await user_or_none(cb)
    if not in_roles(user, COMPLAINT_VIEW_ROLES):
        return await cb.answer("Нет доступа", show_alert=True)
    await state.clear()
    if user["role"] == ROLE_CURATOR:
        stores = await db.fetchall("SELECT * FROM stores ORDER BY name")
        if not stores:
            await smart_edit(cb.message, "Магазинов пока нет.")
            return await cb.answer()
        b = InlineKeyboardBuilder()
        for s in stores:
            b.button(text=s["name"], callback_data=f"cmp:list:{s['id']}")
        b.button(text="⬅️ В меню", callback_data="menu:home")
        b.adjust(1)
        await smart_edit(cb.message, "Выберите магазин:", b.as_markup())
    else:
        await list_complaints(cb.message, user, user["store_id"])
    await cb.answer()


@router.callback_query(F.data.startswith("cmp:list:"))
async def cmp_list(cb: CallbackQuery):
    user = await user_or_none(cb)
    if not in_roles(user, COMPLAINT_VIEW_ROLES):
        return await cb.answer("Нет доступа", show_alert=True)
    if user["role"] != ROLE_CURATOR and user["store_id"] != int(cb.data.rsplit(":", 1)[1]):
        return await cb.answer("Это не ваш магазин", show_alert=True)
    await list_complaints(cb.message, user, int(cb.data.rsplit(":", 1)[1]))
    await cb.answer()


async def list_complaints(message: Message, user: dict, store_id: int) -> None:
    items = await complaints.open_for_store(store_id)
    if not items:
        await smart_edit(message, "Открытых жалоб нет 🎉")
        return
    lines = [f"📥 Открытых жалоб: {len(items)}", ""]
    lines += [f"{i}. {_short_line(c)}" for i, c in enumerate(items, 1)]
    lines += ["", "Нажмите на жалобу ниже, чтобы открыть карточку и действовать."]
    await smart_edit(message, "\n".join(lines), kb.complaint_list_buttons(items))


@router.callback_query(F.data.startswith("cmp:view:"))
async def cmp_view(cb: CallbackQuery):
    """Полная карточка жалобы (на месте списка) с кнопкой «Назад»."""
    parts = cb.data.split(":")           # cmp:view:{id}[:{src}]  src: c=жалобы, p=выплаты
    complaint_id = int(parts[2])
    src = parts[3] if len(parts) > 3 else "c"
    user = await user_or_none(cb)
    c = await complaints.get_with_context(complaint_id)
    if not c or not in_roles(user, COMPLAINT_VIEW_ROLES):
        return await cb.answer("Нет доступа", show_alert=True)
    if user["role"] not in (ROLE_CURATOR, ROLE_ANALYST) and user["store_id"] != c["store_id"]:
        return await cb.answer("Это не ваш магазин", show_alert=True)
    markup = kb.add_back(await markup_for(user, c), f"cmp:back:{src}")
    await smart_edit(cb.message, complaints.card(c), markup, photo=c["photo_file_id"])
    await cb.answer()


@router.callback_query(F.data.startswith("cmp:back:"))
async def cmp_back(cb: CallbackQuery, state: FSMContext):
    """«⬅️ Назад» из карточки — к списку жалоб или выплатам."""
    await state.clear()
    src = cb.data.rsplit(":", 1)[1]
    user = await user_or_none(cb)
    if not in_roles(user, COMPLAINT_VIEW_ROLES):
        return await cb.answer("Нет доступа", show_alert=True)
    if src == "p":
        if not in_roles(user, (ROLE_SENIOR, ROLE_CURATOR)):
            return await cb.answer("Выплаты доступны старшим и куратору", show_alert=True)
        await render_payouts(cb.message, user)
    else:
        if user["role"] == ROLE_CURATOR:
            stores = await db.fetchall("SELECT * FROM stores ORDER BY name")
            b = InlineKeyboardBuilder()
            for s in stores:
                b.button(text=s["name"], callback_data=f"cmp:list:{s['id']}")
            b.button(text="⬅️ В меню", callback_data="menu:home")
            b.adjust(1)
            await smart_edit(cb.message, "Выберите магазин:", b.as_markup())
        else:
            await list_complaints(cb.message, user, user["store_id"])
    await cb.answer()


@router.callback_query(F.data.startswith("cmp:cancel:"))
async def cmp_cancel(cb: CallbackQuery, state: FSMContext):
    """«❌ Отмена» на вопросе бота — возврат к карточке жалобы."""
    await state.clear()
    complaint_id = int(cb.data.rsplit(":", 1)[1])
    user = await user_or_none(cb)
    c = await complaints.get_with_context(complaint_id)
    if not c or not in_roles(user, COMPLAINT_VIEW_ROLES):
        return await cb.answer("Нет доступа", show_alert=True)
    markup = kb.add_back(await markup_for(user, c), "cmp:back:c")
    await smart_edit(cb.message, complaints.card(c), markup, photo=c["photo_file_id"])
    await cb.answer("Отменено")


@router.callback_query(F.data == "menu:report")
async def menu_report(cb: CallbackQuery):
    user = await user_or_none(cb)
    if not in_roles(user, (ROLE_CURATOR,)):
        return await cb.answer("Отчёт доступен куратору", show_alert=True)
    await smart_edit(cb.message, await reports.weekly_report(), kb.home_markup())
    await cb.answer()


@router.callback_query(F.data == "menu:payouts")
async def menu_payouts(cb: CallbackQuery, state: FSMContext):
    user = await user_or_none(cb)
    if not in_roles(user, (ROLE_SENIOR, ROLE_CURATOR)):
        return await cb.answer("Выплаты доступны старшим и куратору", show_alert=True)
    await state.clear()
    await render_payouts(cb.message, user)
    await cb.answer()


async def render_payouts(message, user: dict) -> None:
    store_id = None if user["role"] == ROLE_CURATOR else user["store_id"]
    with_store = user["role"] == ROLE_CURATOR

    pending = await complaints.payout_queue(store_id)
    confirmed = await complaints.confirmed_queue(store_id)
    if not pending and not confirmed:
        return await smart_edit(message, "Очередей выплат нет 🎉", kb.home_markup())

    all_items: list[dict] = []
    lines: list[str] = []
    if pending:
        lines += [f"💸 Ожидают подтверждения: {len(pending)}"]
        lines += [f"{i}. {_short_line(c, with_store)}" for i, c in enumerate(pending, 1)]
        all_items += pending
    if confirmed:
        if lines:
            lines.append("")
        lines += [f"💵 К выплате (уже подтверждены): {len(confirmed)}"]
        lines += [f"{i}. {_short_line(c, with_store)}" for i, c in enumerate(confirmed, 1)]
        all_items += confirmed
    lines += ["", "Нажмите на жалобу ниже, чтобы открыть карточку и подтвердить выплату."]
    markup = kb.complaint_list_buttons(all_items, with_store, src="p")
    await smart_edit(message, "\n".join(lines), kb.add_back(markup, "menu:home"))


# ---------------------------------------------------------------- обход

async def begin_checkup(cb: CallbackQuery, state: FSMContext, store_id: int) -> None:
    testers = await checkups.active_testers(store_id)
    if not testers:
        await smart_edit(cb.message, "В этом магазине пока нет активных тестеров в базе.")
        await cb.answer()
        return
    open_cmps = await complaints.open_for_store(store_id)
    checkup_id = await checkups.create(cb.from_user.id, store_id)
    await state.set_state(CheckupWalk.walking)
    await state.set_data({
        "checkup_id": checkup_id,
        "store_id": store_id,
        "testers": [t["id"] for t in testers],
        "idx": 0,
        "card_msg_id": cb.message.message_id,
    })
    prefix = ""
    if open_cmps:
        prefix = (f"⚠️ По магазину {len(open_cmps)} открытых жалоб — посмотрите их в разделе «Жалобы».\n\n")
    if users.role(await users.get(cb.from_user.id)) == ROLE_SENIOR:
        prefix += "⭐️ Личная проверка старшего — учитывается в недельном отчёте.\n\n"
    # Первая карточка редактирует сообщение, на котором нажали «Начать обход»
    await send_card(cb.bot, cb.from_user.id, state, edit_message=cb.message, prefix=prefix)
    await cb.answer()


async def send_card(bot: Bot, chat_id: int, state: FSMContext,
                    edit_message=None, prefix: str = "") -> None:
    data = await state.get_data()
    idx, tester_ids = data["idx"], data["testers"]
    if idx >= len(tester_ids):
        return await finish_checkup(bot, chat_id, state, edit_message)
    t = await db.fetchone("SELECT * FROM testers WHERE id = ?", (tester_ids[idx],))
    text = (f"{prefix}🧪 [{idx + 1}/{len(tester_ids)}] {t['brand']} — {t['product'] or '—'}\n"
            f"📍 {t['location'] or '—'}")
    markup = kb.checkup_buttons()

    if edit_message is not None:
        msg = await smart_edit(edit_message, text, markup)
    elif data.get("card_msg_id"):
        try:  # редактируем существующую карточку обхода
            await bot.edit_message_text(text, chat_id=chat_id,
                                        message_id=data["card_msg_id"], reply_markup=markup)
            msg = None
        except Exception:
            msg = await bot.send_message(chat_id, text, reply_markup=markup)
    else:
        msg = await bot.send_message(chat_id, text, reply_markup=markup)
    if msg is not None and getattr(msg, "message_id", None):
        await state.update_data(card_msg_id=msg.message_id)


async def record_and_next(cb: CallbackQuery, state: FSMContext, status: str) -> None:
    data = await state.get_data()
    if cb.message and cb.message.message_id != data.get("card_msg_id"):
        return await cb.answer("Это старая карточка — текущий тестер другой.", show_alert=True)
    await checkups.add_item(data["checkup_id"], data["testers"][data["idx"]], status)
    await cb.answer(f"Записано: {CHECK_LABELS.get(status, status)}")
    data["idx"] += 1
    await state.update_data(idx=data["idx"])
    if data["idx"] >= len(data["testers"]):
        await finish_checkup(cb.bot, cb.from_user.id, state, edit_message=cb.message)
    else:
        # та же карточка превращается в следующий тестер
        await send_card(cb.bot, cb.from_user.id, state, edit_message=cb.message)


async def finish_checkup(bot: Bot, chat_id: int, state: FSMContext,
                         edit_message=None) -> None:
    data = await state.get_data()
    await checkups.finish(data["checkup_id"])
    summary = await checkups.summary(data["checkup_id"])
    store_id = data["store_id"]
    await state.clear()
    if edit_message is not None:
        await smart_edit(edit_message, summary)
    else:
        await bot.send_message(chat_id, summary)
    await notifier.notify_checkup_summary(bot, store_id, summary, exclude_tg=chat_id)


@router.callback_query(CheckupWalk.walking, F.data.startswith("chk:ans:"))
async def chk_answer(cb: CallbackQuery, state: FSMContext):
    status = cb.data.split(":", 2)[2]
    if status == "bad":
        try:
            await cb.message.edit_reply_markup(reply_markup=kb.problem_buttons())
        except Exception:
            pass
        return await cb.answer()
    await record_and_next(cb, state, status)


@router.callback_query(CheckupWalk.walking, F.data.startswith("chk:bad:"))
async def chk_bad(cb: CallbackQuery, state: FSMContext):
    status = cb.data.split(":", 2)[2]
    await record_and_next(cb, state, status)


@router.callback_query(CheckupWalk.walking, F.data == "chk:back")
async def chk_back(cb: CallbackQuery):
    try:
        await cb.message.edit_reply_markup(reply_markup=kb.checkup_buttons())
    except Exception:
        pass
    await cb.answer()


@router.callback_query(CheckupWalk.walking, F.data == "chk:stop")
async def chk_stop(cb: CallbackQuery, state: FSMContext):
    await cb.answer()
    await finish_checkup(cb.bot, cb.from_user.id, state, edit_message=cb.message)


@router.callback_query(F.data.startswith("chk:"))
async def chk_stale(cb: CallbackQuery, state: FSMContext):
    """Кнопки от старого обхода (например, после перезапуска бота)."""
    if await state.get_state() == CheckupWalk.walking:
        return  # уже обработано специализированным хендлером выше
    await cb.answer("Обход уже не активен. Начните новый: /menu", show_alert=True)


# ---------------------------------------------------------------- жалобы: действия

def _perm_guard(user: dict | None, c: dict | None, action: str) -> str | None:
    """Возвращает текст ошибки, если действие недоступно; None — если доступно."""
    if not c:
        return "Жалоба не найдена"
    if not user or not in_roles(user, COMPLAINT_VIEW_ROLES):
        return "Нет доступа"
    if action not in complaints.action_perms(user, c):
        return "Действие недоступно для вашей роли на этой жалобе"
    return None


@router.callback_query(F.data.startswith("cmp:take:"))
async def cmp_take(cb: CallbackQuery):
    user = await user_or_none(cb)
    c = await complaints.get_with_context(int(cb.data.rsplit(":", 1)[1]))
    if err := _perm_guard(user, c, "take"):
        return await cb.answer(err, show_alert=True)
    if not _can_touch_store(user, c):
        return await cb.answer("Это жалоба другого магазина", show_alert=True)
    if c["status"] != "new":
        return await cb.answer("Уже в работе или закрыта")
    await complaints.take(c["id"], cb.from_user.id)
    c = await complaints.get_with_context(c["id"])
    await notifier.notify_taken(cb.bot, c, c["taken_by_name"])
    await refresh_card(cb, user, c)
    await cb.answer("Взято в работу ⏳")


@router.callback_query(F.data.startswith("cmp:done:"))
async def cmp_done(cb: CallbackQuery, state: FSMContext):
    user = await user_or_none(cb)
    c = await complaints.get_with_context(int(cb.data.rsplit(":", 1)[1]))
    if err := _perm_guard(user, c, "resolve"):
        return await cb.answer(err, show_alert=True)
    if not _can_touch_store(user, c):
        return await cb.answer("Это жалоба другого магазина", show_alert=True)
    if c["status"] == "resolved":
        return await cb.answer("Уже решена")
    await state.set_state(ResolveNote.note)
    await state.update_data(complaint_id=c["id"])
    await smart_edit(
        cb.message,
        "🛠 Что сделано по жалобе? Ответьте текстом\n"
        "(например: «заменил тестер», «почистил флакон, долил»)\n\n"
        "Или нажмите «Без описания».",
        kb.prompt_buttons("cmp:note_skip", f"cmp:cancel:{c['id']}", "Без описания ➡️"),
    )
    await cb.answer()


@router.message(ResolveNote.note, F.text)
async def resolve_note_text(message: Message, state: FSMContext, bot: Bot):
    await do_resolve(message, state, bot, message.text.strip()[:500])


@router.callback_query(ResolveNote.note, F.data == "cmp:note_skip")
async def resolve_note_skip(cb: CallbackQuery, state: FSMContext, bot: Bot):
    await do_resolve(cb.message, state, bot, "")
    await cb.answer()


async def do_resolve(message: Message, state: FSMContext, bot: Bot, note: str) -> None:
    data = await state.get_data()
    complaint_id = data.get("complaint_id")
    user = await users.get(message.from_user.id)
    c = await complaints.get_with_context(complaint_id) if complaint_id else None
    if not c or not user:
        await state.clear()
        return await message.answer("Жалоба не найдена.")
    if "resolve" not in complaints.action_perms(user, c):
        await state.clear()
        return await message.answer("Действие больше недоступно (статус жалобы изменился).")
    await complaints.resolve(c["id"], message.from_user.id, note)
    c = await complaints.get_with_context(c["id"])
    await notifier.notify_resolved(bot, c, c["resolved_by_name"])
    await state.clear()
    await message.answer(
        f"✅ Жалоба №{c['id']} закрыта.\n"
        "💸 Выплата бонусов покупателю — после подтверждения старшим/куратором (раздел «Выплаты»)."
    )


# ---------------------------------------------------------------- отклонение (senior/curator)

@router.callback_query(F.data.startswith("cmp:reject:"))
async def cmp_reject(cb: CallbackQuery, state: FSMContext):
    user = await user_or_none(cb)
    c = await complaints.get_with_context(int(cb.data.rsplit(":", 1)[1]))
    if err := _perm_guard(user, c, "reject"):
        return await cb.answer(err, show_alert=True)
    await state.set_state(RejectNote.note)
    await state.update_data(complaint_id=c["id"])
    await smart_edit(
        cb.message,
        f"🚫 Отклонить жалобу №{c['id']} как ложную?\n\n"
        "Укажите причину текстом (например: «тестер на месте, жалобу не удалось подтвердить»)\n\n"
        "Или нажмите «Без причины».",
        kb.prompt_buttons("cmp:reject_skip", f"cmp:cancel:{c['id']}", "Без причины ➡️"),
    )
    await cb.answer()


@router.message(RejectNote.note, F.text)
async def reject_note_text(message: Message, state: FSMContext, bot: Bot):
    await do_reject(message, state, bot, message.text.strip()[:500])


@router.callback_query(RejectNote.note, F.data == "cmp:reject_skip")
async def reject_note_skip(cb: CallbackQuery, state: FSMContext, bot: Bot):
    await do_reject(cb.message, state, bot, "")
    await cb.answer()


async def do_reject(message: Message, state: FSMContext, bot: Bot, reason: str) -> None:
    data = await state.get_data()
    complaint_id = data.get("complaint_id")
    user = await users.get(message.from_user.id)
    c = await complaints.get_with_context(complaint_id) if complaint_id else None
    if not c or not user:
        await state.clear()
        return await message.answer("Жалоба не найдена.")
    if "reject" not in complaints.action_perms(user, c):
        await state.clear()
        return await message.answer("Действие больше недоступно (статус жалобы изменился).")
    await complaints.reject(c["id"], message.from_user.id, reason)
    c = await complaints.get_with_context(c["id"])
    await notifier.notify_rejected(bot, c)
    await state.clear()
    await message.answer(f"🚫 Жалоба №{c['id']} отклонена. Покупатель уведомлён.")


# ---------------------------------------------------------------- выплаты (senior/curator)

@router.callback_query(F.data.startswith("cmp:confirm:"))
async def cmp_confirm_payout(cb: CallbackQuery):
    user = await user_or_none(cb)
    c = await complaints.get_with_context(int(cb.data.rsplit(":", 1)[1]))
    if err := _perm_guard(user, c, "confirm"):
        if c and complaints.payout_limit_reached(c):
            return await cb.answer(
                f"Лимит: покупатель уже получил {BONUS_AMOUNT} б. сегодня. "
                f"Выплата по этой жалобе не подтверждается.", show_alert=True)
        return await cb.answer(err, show_alert=True)
    await complaints.confirm_payout(c["id"], cb.from_user.id)
    c = await complaints.get_with_context(c["id"])
    await notifier.notify_payout_confirmed(cb.bot, c, c["payout_confirmed_by_name"])
    await refresh_card(cb, user, c)
    await cb.answer("Выплата подтверждена 💸")


@router.callback_query(F.data.startswith("cmp:paid:"))
async def cmp_mark_paid(cb: CallbackQuery):
    user = await user_or_none(cb)
    c = await complaints.get_with_context(int(cb.data.rsplit(":", 1)[1]))
    if err := _perm_guard(user, c, "paid"):
        return await cb.answer(err, show_alert=True)
    await complaints.mark_paid(c["id"], cb.from_user.id)
    c = await complaints.get_with_context(c["id"])
    await notifier.notify_paid(cb.bot, c, c["payout_paid_by_name"])
    await refresh_card(cb, user, c)
    await cb.answer("Отмечено как выплаченное 💰")


async def refresh_card(cb: CallbackQuery, user: dict, c: dict) -> None:
    markup = await markup_for(user, c)
    await smart_edit(cb.message, complaints.card(c), markup, photo=c["photo_file_id"])
