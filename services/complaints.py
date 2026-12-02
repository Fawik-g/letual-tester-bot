"""Жалобы: создание, отклонение, выплаты, права действий."""
from datetime import datetime

import db
from constants import BONUS_AMOUNT, COMPLAINT_STATUS, ISSUE_LABELS, PAYOUT_LABELS
from services.users import ROLE_ANALYST, ROLE_CURATOR, ROLE_SENIOR


def fmt_dt(value: str | None) -> str:
    if not value:
        return "—"
    try:
        return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").strftime("%d.%m %H:%M")
    except ValueError:
        return value


async def find_tester_by_code(code: str) -> dict | None:
    return await db.fetchone(
        """SELECT t.*, s.name AS store_name
           FROM testers t
           JOIN stores s ON s.id = t.store_id
           WHERE UPPER(t.code) = UPPER(?) AND t.is_active = 1""",
        (code,),
    )


async def create(tester_id: int, customer_tg_id: int, issue_type: str,
                 comment: str, photo_file_id: str | None) -> int:
    tester = await db.fetchone("SELECT store_id FROM testers WHERE id = ?", (tester_id,))
    return await db.execute(
        """INSERT INTO complaints (tester_id, store_id, customer_tg_id, issue_type, comment, photo_file_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (tester_id, tester["store_id"], customer_tg_id, issue_type, comment, photo_file_id),
    )


_CONTEXT_SQL = """SELECT c.*,
                  t.brand, t.product, t.location, t.code AS tester_code,
                  s.name AS store_name,
                  (SELECT full_name FROM users WHERE tg_id = c.taken_by)   AS taken_by_name,
                  (SELECT full_name FROM users WHERE tg_id = c.resolved_by) AS resolved_by_name,
                  (SELECT role      FROM users WHERE tg_id = c.resolved_by) AS resolved_by_role,
                  (SELECT full_name FROM users WHERE tg_id = c.rejected_by) AS rejected_by_name,
                  (SELECT full_name FROM users WHERE tg_id = c.payout_confirmed_by) AS payout_confirmed_by_name,
                  (SELECT full_name FROM users WHERE tg_id = c.payout_paid_by) AS payout_paid_by_name,
                  (SELECT COUNT(*) FROM complaints cc
                   WHERE cc.customer_tg_id = c.customer_tg_id
                     AND cc.payout_status IN ('confirmed', 'paid')
                     AND date(cc.payout_confirmed_at) = date('now', 'localtime')) AS customer_bonus_today
           FROM complaints c
           JOIN testers t ON t.id = c.tester_id
           JOIN stores s  ON s.id = c.store_id"""


def payout_limit_reached(c: dict) -> bool:
    """Покупатель уже получил дневной лимит бонусов (одно подтверждение в день)."""
    return bool(c.get("customer_bonus_today"))


async def get_with_context(complaint_id: int) -> dict | None:
    return await db.fetchone(_CONTEXT_SQL + " WHERE c.id = ?", (complaint_id,))


async def open_for_store(store_id: int) -> list[dict]:
    return await db.fetchall(
        _CONTEXT_SQL + " WHERE c.store_id = ? AND c.status IN ('new', 'in_progress') ORDER BY c.created_at",
        (store_id,),
    )


async def payout_queue(store_id: int | None = None) -> list[dict]:
    """Решённые жалобы, ожидающие подтверждения выплаты (payout_status='')."""
    where = "AND s.id = ?" if store_id else ""
    params = (store_id,) if store_id else ()
    return await db.fetchall(
        _CONTEXT_SQL + f" WHERE c.status = 'resolved' AND c.payout_status = '' {where} ORDER BY c.resolved_at",
        params,
    )


async def confirmed_queue(store_id: int | None = None) -> list[dict]:
    """Подтверждённые выплаты, ещё не выплаченные."""
    where = "AND s.id = ?" if store_id else ""
    params = (store_id,) if store_id else ()
    return await db.fetchall(
        _CONTEXT_SQL + f" WHERE c.status = 'resolved' AND c.payout_status = 'confirmed' {where} ORDER BY c.payout_confirmed_at",
        params,
    )


async def take(complaint_id: int, tg_id: int) -> None:
    await db.execute(
        "UPDATE complaints SET status = 'in_progress', taken_by = ? WHERE id = ? AND status = 'new'",
        (tg_id, complaint_id),
    )


async def resolve(complaint_id: int, tg_id: int, resolution: str) -> None:
    await db.execute(
        """UPDATE complaints
           SET status = 'resolved',
               resolved_by = ?,
               resolved_at = datetime('now', 'localtime'),
               resolution = ?
           WHERE id = ?""",
        (tg_id, resolution, complaint_id),
    )


async def reject(complaint_id: int, tg_id: int, reason: str) -> None:
    await db.execute(
        """UPDATE complaints
           SET status = 'rejected',
               rejected_by = ?,
               rejected_at = datetime('now', 'localtime'),
               reject_reason = ?,
               payout_status = ''
           WHERE id = ?""",
        (tg_id, reason, complaint_id),
    )


async def confirm_payout(complaint_id: int, tg_id: int) -> None:
    await db.execute(
        """UPDATE complaints
           SET payout_status = 'confirmed',
               payout_confirmed_by = ?,
               payout_confirmed_at = datetime('now', 'localtime')
           WHERE id = ?""",
        (tg_id, complaint_id),
    )


async def mark_paid(complaint_id: int, tg_id: int) -> None:
    await db.execute(
        """UPDATE complaints
           SET payout_status = 'paid',
               payout_paid_by = ?,
               payout_paid_at = datetime('now', 'localtime')
           WHERE id = ?""",
        (tg_id, complaint_id),
    )


def _store_ok(user: dict, c: dict) -> bool:
    """Пользователь относится к магазину жалобы (куратор — ко всем)."""
    if user["role"] == ROLE_CURATOR:
        return True
    return bool(user.get("store_id")) and user["store_id"] == c["store_id"]


def action_perms(user: dict, c: dict) -> set[str]:
    """Какие кнопки-действия доступны пользователю на этой жалобе.

    Матрица (принцип четырёх глаз для выплат):
    - consultant: взять / решить
    - senior своего магазина: взять / отклонить / решить / подтвердить выплату
    - curator (все магазины): взять / отклонить / решить / подтвердить / «выплачено»
    - analyst: только просмотр, никаких действий
    Особые правила подтверждения выплаты:
    - кто закрыл жалобу — сам себе не подтверждает;
    - если жалобу закрыл senior — подтверждает только curator;
    - дневной лимит: не больше одного подтверждения (50 б.) покупателю в день.
    """
    perms: set[str] = set()
    if not user or user["role"] in (ROLE_ANALYST,):
        return perms

    role = user["role"]
    if not _store_ok(user, c):
        return perms

    if c["status"] == "new":
        perms |= {"take"}
        if role in (ROLE_SENIOR, ROLE_CURATOR):
            perms.add("reject")
    elif c["status"] == "in_progress":
        perms.add("resolve")
        if role in (ROLE_SENIOR, ROLE_CURATOR):
            perms.add("reject")
    elif c["status"] == "resolved":
        if c["payout_status"] == "":
            # Дневной лимит: не больше 50 бонусов покупателю в день
            limit_ok = not payout_limit_reached(c)
            if role == ROLE_CURATOR:
                allowed = limit_ok and c["resolved_by"] != user["tg_id"]
            elif role == ROLE_SENIOR:
                allowed = (limit_ok
                           and c["resolved_by"] != user["tg_id"]
                           and c["resolved_by_role"] != ROLE_SENIOR)
            else:
                allowed = False
            if allowed:
                perms.add("confirm")
        elif c["payout_status"] == "confirmed" and role == ROLE_CURATOR:
            perms.add("paid")
    return perms


async def customer_stats(tg_id: int) -> str:
    """Сводка бонусов покупателя + последние жалобы."""
    s = await db.fetchone(
        """SELECT SUM(payout_status = 'paid') AS paid_cnt,
                  SUM(payout_status = 'confirmed') AS confirmed_cnt,
                  SUM(status = 'resolved' AND payout_status = '') AS pending_cnt,
                  SUM(payout_status IN ('paid', 'confirmed')
                      AND date(payout_confirmed_at) = date('now', 'localtime')) AS today_cnt
           FROM complaints WHERE customer_tg_id = ?""",
        (tg_id,),
    )
    paid = (s["paid_cnt"] or 0) * BONUS_AMOUNT
    confirmed = (s["confirmed_cnt"] or 0) * BONUS_AMOUNT
    pending = s["pending_cnt"] or 0
    today = (s["today_cnt"] or 0) * BONUS_AMOUNT

    lines = [
        "🎁 Ваши бонусы за жалобы",
        "",
        f"💰 Выплачено всего: {paid} б.",
        f"💵 Подтверждено к выплате: {confirmed} б.",
        f"⏳ Ожидают подтверждения: {pending}",
        f"📅 Заработано сегодня: {today} б.",
        "",
        f"Лимит: {BONUS_AMOUNT} б. в день (за одну подтверждённую жалобу).",
    ]

    history = await db.fetchall(
        """SELECT c.id, c.status, c.payout_status, c.created_at, t.brand
           FROM complaints c
           JOIN testers t ON t.id = c.tester_id
           WHERE c.customer_tg_id = ?
           ORDER BY c.id DESC LIMIT 5""",
        (tg_id,),
    )
    if history:
        lines += ["", "📋 Последние жалобы:"]
        for h in history:
            when = (h["created_at"] or "")[5:10]  # MM-DD -> дд.мм
            if when:
                dd, mm = when.split("-")
                when = f"{dd}.{mm}"
            status = COMPLAINT_STATUS.get(h["status"], h["status"])
            if h["status"] == "resolved" and h["payout_status"] == "paid":
                status = f"💰 Выплачено {BONUS_AMOUNT} б."
            elif h["status"] == "resolved" and h["payout_status"] == "confirmed":
                status = f"💵 К выплате {BONUS_AMOUNT} б."
            elif h["status"] == "resolved":
                status = "⏳ Ожидает подтверждения"
            lines.append(f"• №{h['id']} · {h['brand']} · {status} · {when}")
    else:
        lines += ["", "Жалоб пока нет: отсканируйте QR у тестера, если заметите проблему."]
    return "\n".join(lines)


def card(c: dict, with_store: bool = True) -> str:
    """Текстовая карточка жалобы."""
    parts = [f"🔴 Жалоба №{c['id']} — {COMPLAINT_STATUS.get(c['status'], c['status'])}"]
    if with_store and c.get("store_name"):
        parts.append(f"🏬 {c['store_name']}")
    parts.append(f"🧪 {c['brand']} — {c['product'] or '—'}")
    if c.get("location"):
        parts.append(f"📍 {c['location']}")
    parts.append(f"❗ {ISSUE_LABELS.get(c['issue_type'], c['issue_type'])}")
    if c["comment"]:
        parts.append(f"💬 {c['comment']}")
    parts.append(f"🕐 {fmt_dt(c['created_at'])}")

    if c["status"] == "in_progress" and c.get("taken_by_name"):
        parts.append(f"👤 В работе: {c['taken_by_name']}")
    if c["status"] == "resolved":
        who = c.get("resolved_by_name") or "сотрудник"
        parts.append(f"✅ Решена ({who}, {fmt_dt(c['resolved_at'])})")
        if c["resolution"]:
            parts.append(f"🛠 {c['resolution']}")
        if c.get("payout_status"):
            parts.append(PAYOUT_LABELS.get(c["payout_status"], c["payout_status"]))
            if c["payout_status"] == "confirmed" and c.get("payout_confirmed_by_name"):
                parts.append(f"   👍 подтвердил: {c['payout_confirmed_by_name']}")
            if c["payout_status"] == "paid" and c.get("payout_paid_by_name"):
                parts.append(f"   💰 выплатил: {c['payout_paid_by_name']} ({fmt_dt(c['payout_paid_at'])})")
        elif payout_limit_reached(c):
            parts.append(f"⚠️ Дневной лимит: покупатель уже получил {BONUS_AMOUNT} б. сегодня — "
                         f"выплата по этой жалобе не подтверждается")
    if c["status"] == "rejected":
        who = c.get("rejected_by_name") or "старший"
        parts.append(f"🚫 Отклонена ({who}, {fmt_dt(c['rejected_at'])})")
        if c["reject_reason"]:
            parts.append(f"📝 Причина: {c['reject_reason']}")
    return "\n".join(parts)
