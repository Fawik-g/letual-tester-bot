"""Уведомления: задачи сотрудникам магазина, выплаты, сводки старшим."""
import logging

from aiogram import Bot

import db
import services.complaints as complaints
import services.users as users
from config import admin_ids
from constants import BONUS_AMOUNT
from keyboards import complaint_actions
from services.users import ROLE_ADMIN, ROLE_CONSULTANT, ROLE_CURATOR, ROLE_SENIOR

log = logging.getLogger(__name__)


async def store_staff_ids(store_id: int, exclude: int | None = None) -> set[int]:
    """Консультанты + старшие конкретного магазина."""
    rows = await db.fetchall(
        "SELECT tg_id FROM users WHERE store_id = ? AND role IN (?, ?)",
        (store_id, ROLE_CONSULTANT, ROLE_SENIOR),
    )
    ids = {r["tg_id"] for r in rows}
    if exclude:
        ids.discard(exclude)
    return ids


async def global_role_ids(role_name: str) -> set[int]:
    rows = await db.fetchall("SELECT tg_id FROM users WHERE role = ?", (role_name,))
    return {r["tg_id"] for r in rows}


async def fallback_admin_ids() -> set[int]:
    """Все админы: из БД и из ADMIN_IDS (.env)."""
    rows = await db.fetchall("SELECT tg_id FROM users WHERE role = ?", (ROLE_ADMIN,))
    return {r["tg_id"] for r in rows} | set(admin_ids())


async def _safe_send(bot: Bot, chat_id: int, text: str, markup=None, photo: str | None = None) -> None:
    try:
        if photo:
            await bot.send_photo(chat_id, photo, caption=text, reply_markup=markup)
        else:
            await bot.send_message(chat_id, text, reply_markup=markup)
    except Exception as e:  # пользователь мог заблокировать бота
        log.warning("Не доставлено %s: %s", chat_id, e)


async def _markup_for(tg_id: int, c: dict):
    """Кнопки-действия по правам конкретного получателя."""
    user = await users.get(tg_id)
    perms = complaints.action_perms(user, c) if user else set()
    return complaint_actions(c["id"], perms)


async def notify_new(bot: Bot, c: dict) -> None:
    """Задача о новой жалобе — персоналу магазина.
    Страховка: если персонала нет — кураторам, затем админам, чтобы жалоба не потерялась."""
    card = complaints.card(c, with_store=True)

    recipients = await store_staff_ids(c["store_id"])
    if recipients:
        text = f"📋 ЗАДАЧА: проверьте тестер в магазине «{c['store_name']}»\n\n{card}"
        for uid in recipients:
            await _safe_send(bot, uid, text, await _markup_for(uid, c), c["photo_file_id"])
        return

    cur_ids = await global_role_ids(ROLE_CURATOR)
    if cur_ids:
        text = (f"⚠️ В магазине «{c['store_name']}» нет назначенного персонала — жалоба доставлена вам.\n"
                f"Назначьте людей: /admin → Магазины → магазин → 👥 Персонал.\n\n{card}")
        for uid in cur_ids:
            await _safe_send(bot, uid, text, await _markup_for(uid, c), c["photo_file_id"])
        return

    text = (f"⚠️ В магазине «{c['store_name']}» нет ни персонала, ни куратора — жалоба доставлена админам.\n\n{card}")
    for uid in await fallback_admin_ids():
        await _safe_send(bot, uid, text, await _markup_for(uid, c), c["photo_file_id"])


async def notify_rejected(bot: Bot, c: dict) -> None:
    """Жалоба отклонена старшим: инфо персоналу + вежливое уведомление покупателю."""
    text = (f"🚫 Жалоба №{c['id']} («{c['brand']}», {c['store_name']}) отклонена как ложная"
            + (f"\n📝 {c['reject_reason']}" if c["reject_reason"] else ""))
    for uid in await store_staff_ids(c["store_id"]):
        await _safe_send(bot, uid, text)

    if c["customer_tg_id"]:
        await _safe_send(
            bot, c["customer_tg_id"],
            f"🚫 Жалоба №{c['id']} отклонена после проверки: проблема не подтвердилась.\n"
            f"Спасибо, что сообщаете — такие проверки помогают нам следить за качеством!"
        )


async def notify_taken(bot: Bot, c: dict, taken_by_name: str) -> None:
    text = (f"⏳ Жалоба №{c['id']} («{c['brand']}», {c['store_name']}) "
            f"взята в работу: {taken_by_name}")
    for uid in await store_staff_ids(c["store_id"], exclude=c["taken_by"]):
        await _safe_send(bot, uid, text)


async def notify_resolved(bot: Bot, c: dict, resolved_by_name: str) -> None:
    text = (f"✅ Жалоба №{c['id']} («{c['brand']}», {c['store_name']}) решена: {resolved_by_name}"
            + (f"\n🛠 {c['resolution']}" if c["resolution"] else ""))
    for uid in await store_staff_ids(c["store_id"], exclude=c["resolved_by"]):
        await _safe_send(bot, uid, text)

    if c["customer_tg_id"]:
        customer_text = (f"✅ Ваша жалоба №{c['id']} решена — тестер «{c['brand']}» "
                         f"в магазине «{c['store_name']}» приведён в порядок.\n"
                         f"После подтверждения вам начислят {BONUS_AMOUNT} бонусов на карту.")
        if c["resolution"]:
            customer_text += f"\n🛠 {c['resolution']}"
        await _safe_send(bot, c["customer_tg_id"], customer_text)


async def notify_payout_confirmed(bot: Bot, c: dict, confirmed_by_name: str) -> None:
    text = (f"💸 Выплата по жалобе №{c['id']} («{c['brand']}», {c['store_name']}) "
            f"подтверждена: {confirmed_by_name}. К выплате: {BONUS_AMOUNT} б.")
    for uid in await store_staff_ids(c["store_id"]):
        await _safe_send(bot, uid, text)

    if c["customer_tg_id"]:
        await _safe_send(
            bot, c["customer_tg_id"],
            f"💵 Отличные новости! Жалоба №{c['id']} подтверждена — "
            f"{BONUS_AMOUNT} бонусов будут начислены на вашу карту лояльности. Спасибо за бдительность!"
        )


async def notify_paid(bot: Bot, c: dict, paid_by_name: str) -> None:
    if c["customer_tg_id"]:
        await _safe_send(
            bot, c["customer_tg_id"],
            f"💰 {BONUS_AMOUNT} бонусов по жалобе №{c['id']} начислены на вашу карту лояльности!"
        )


async def notify_checkup_summary(bot: Bot, store_id: int, summary: str,
                                 exclude_tg: int | None = None) -> None:
    """Сводка по завершённому обходу — старшим магазина."""
    for senior in await users.store_seniors(store_id):
        if senior["tg_id"] == exclude_tg:
            continue
        await _safe_send(bot, senior["tg_id"], f"📝 Сводка обхода вашего магазина:\n\n{summary}")
