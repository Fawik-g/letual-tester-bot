"""Недельный отчёт куратору: жалобы, обходы, бюджет бонусов."""
import db
from constants import BONUS_AMOUNT


async def weekly_report() -> str:
    """Сводка за последние 7 дней по всем магазинам + бюджет бонусов."""
    stores = await db.fetchall("SELECT * FROM stores ORDER BY name")

    lines = ["📊 Недельный отчёт (7 дней)", ""]
    total_all = 0
    for s in stores:
        sid = s["id"]
        cs = await db.fetchone(
            """SELECT COUNT(*) AS total,
                      SUM(status IN ('new','in_progress')) AS open_cnt,
                      SUM(status = 'resolved') AS resolved_cnt,
                      SUM(status = 'rejected') AS rejected_cnt,
                      AVG(CASE WHEN resolved_at IS NOT NULL
                          THEN (julianday(resolved_at) - julianday(created_at)) * 24 END) AS avg_h
               FROM complaints
               WHERE store_id = ? AND created_at >= datetime('now', 'localtime', '-7 days')""",
            (sid,),
        )
        ck = await db.fetchone(
            """SELECT COUNT(*) AS n FROM checkups
               WHERE store_id = ? AND day >= date('now', 'localtime', '-6 days')""",
            (sid,),
        )
        spot = await db.fetchone(
            """SELECT COUNT(*) AS n FROM checkup_items ci
               JOIN checkups ck ON ck.id = ci.checkup_id
               JOIN users u ON u.tg_id = ck.employee_tg_id
               WHERE ck.store_id = ? AND u.role = 'senior'
                 AND ck.day >= date('now', 'localtime', '-6 days')""",
            (sid,),
        )
        total = cs["total"] or 0
        total_all += total
        avg = f", ср. решение {cs['avg_h']:.1f} ч" if cs["avg_h"] is not None else ""
        lines.append(f"🏬 {s['name']}")
        lines.append(
            f"   Жалобы: {total} (открыто {cs['open_cnt'] or 0}, "
            f"решено {cs['resolved_cnt'] or 0}, отклонено {cs['rejected_cnt'] or 0}{avg})"
        )
        lines.append(f"   Обходы: {ck['n']}, проверки старших: {spot['n']} тестеров")

    if not stores:
        lines.append("Магазинов пока нет.")
        lines.append("")

    # Бюджет бонусов (за всё время, по подтверждённым/выплаченным)
    pending = await db.fetchone(
        "SELECT COUNT(*) AS n FROM complaints WHERE status = 'resolved' AND payout_status = ''"
    )
    to_pay = await db.fetchone(
        "SELECT COUNT(*) AS n FROM complaints WHERE payout_status = 'confirmed'"
    )
    paid = await db.fetchone(
        "SELECT COUNT(*) AS n FROM complaints WHERE payout_status = 'paid'"
    )
    budget_pending = (pending["n"] or 0) * BONUS_AMOUNT
    budget_topay = (to_pay["n"] or 0) * BONUS_AMOUNT
    budget_paid = (paid["n"] or 0) * BONUS_AMOUNT

    lines += [
        "",
        f"💰 Бюджет бонусов ({BONUS_AMOUNT} б. за подтверждённую жалобу):",
        f"   Ожидают подтверждения: {pending['n'] or 0} ({budget_pending} б.)",
        f"   К выплате: {to_pay['n'] or 0} ({budget_topay} б.)",
        f"   Выплачено всего: {paid['n'] or 0} ({budget_paid} б.)",
    ]

    queue = await db.fetchall(
        """SELECT c.id, s.name AS store_name, t.brand
           FROM complaints c
           JOIN testers t ON t.id = c.tester_id
           JOIN stores s ON s.id = c.store_id
           WHERE c.status = 'resolved' AND c.payout_status = ''
           ORDER BY c.resolved_at LIMIT 10"""
    )
    if queue:
        lines += ["", "⏳ Ждут подтверждения выплаты:"]
        lines += [f"   №{q['id']} — {q['brand']} ({q['store_name']})" for q in queue]
        remaining = (pending["n"] or 0) - len(queue)
        if remaining > 0:
            lines.append(f"   …и ещё {remaining}")
    return "\n".join(lines)
