"""Автономный smoke-тест логики без Telegram: миграция, роли, права, жалобы, выплаты, отчёты, QR.

Запуск: python smoke_test.py  (создаёт и удаляет временную базу smoke_test.db)
"""
import asyncio
import io
import os
import sqlite3
import zipfile

# Временная база и тестовый админ — до импорта модулей, читающих config
ADMIN_TG, STAFF_TG, CUSTOMER_TG = 111, 222, 333
SENIOR_TG, CURATOR_TG, ANALYST_TG = 444, 555, 666
os.environ["DB_PATH"] = "smoke_test.db"
os.environ["ADMIN_IDS"] = str(ADMIN_TG)

# --- Подготовка СТАРОЙ схемы для проверки миграции (до импорта db) ---
if os.path.exists("smoke_test.db"):
    os.remove("smoke_test.db")
old = sqlite3.connect("smoke_test.db")
old.executescript("""
CREATE TABLE complaints (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    tester_id      INTEGER NOT NULL,
    store_id       INTEGER NOT NULL,
    customer_tg_id INTEGER,
    issue_type     TEXT NOT NULL,
    comment        TEXT NOT NULL DEFAULT '',
    photo_file_id  TEXT,
    status         TEXT NOT NULL DEFAULT 'new',
    created_at     TEXT NOT NULL DEFAULT (datetime('now', 'localtime')),
    taken_by       INTEGER,
    resolved_at    TEXT,
    resolved_by    INTEGER,
    resolution     TEXT NOT NULL DEFAULT ''
);
CREATE TABLE users (
    tg_id      INTEGER PRIMARY KEY,
    full_name  TEXT NOT NULL DEFAULT '',
    username   TEXT NOT NULL DEFAULT '',
    role       TEXT NOT NULL DEFAULT 'customer',
    store_id   INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
INSERT INTO users (tg_id, full_name, role) VALUES (777, 'Старый Сотрудник', 'employee');
""")
old.commit()
old.close()

import db  # noqa: E402
import notifier  # noqa: E402
import services.checkups as checkups  # noqa: E402
import services.complaints as complaints  # noqa: E402
import services.qr as qr  # noqa: E402
import services.reports as reports  # noqa: E402
import services.users as users  # noqa: E402


def check(name: str, cond: bool) -> None:
    mark = "✅" if cond else "❌"
    print(f"{mark} {name}")
    if not cond:
        raise SystemExit(f"Тест провален: {name}")


def perms_of(role: str, tg_id: int, store_id: int | None, c: dict) -> set[str]:
    user = {"tg_id": tg_id, "role": role, "store_id": store_id}
    return complaints.action_perms(user, c)


async def run_checks() -> None:
    await db.init()

    # --- миграция: новые колонки появились, employee → consultant
    cols = {r["name"] for r in await db.fetchall("PRAGMA table_info(complaints)")}
    check("миграция: колонки выплат/отклонений добавлены",
          {"rejected_by", "reject_reason", "payout_status", "payout_paid_by"} <= cols)
    migrated = await db.fetchone("SELECT role FROM users WHERE tg_id = 777")
    check("миграция: роль employee переименована в consultant", migrated["role"] == "consultant")

    # --- магазин и тестер
    store_id = await db.execute(
        "INSERT INTO stores (name, address) VALUES ('Тест-магазин', 'ул. Тестовая 1')"
    )
    other_store_id = await db.execute(
        "INSERT INTO stores (name, address) VALUES ('Другой магазин', 'ул. Другая 2')"
    )
    code = qr.gen_tester_code()
    tester_id = await db.execute(
        "INSERT INTO testers (store_id, code, brand, product, location) VALUES (?, ?, ?, ?, ?)",
        (store_id, code, "Dior", "J'adore 50мл", "Полка 1"),
    )
    found = await complaints.find_tester_by_code(code.lower())
    check("тестер находится по коду (без регистра)", found and found["id"] == tester_id)

    # --- роли
    await users.upsert(ADMIN_TG, "Админ Тестов", "admin_bot")
    await users.promote(CUSTOMER_TG, "customer")
    await users.promote(STAFF_TG, "consultant", store_id, "Консультант Тестов", "staff_bot")
    await users.promote(SENIOR_TG, "senior", store_id, "Старший Тестов")
    await users.promote(CURATOR_TG, "curator", None, "Куратор Тестов")
    await users.promote(ANALYST_TG, "analyst", None, "Аналитик Тестов")
    check("админ из .env получил роль admin", (await users.get(ADMIN_TG))["role"] == "admin")
    check("старший привязан к магазину", (await users.get(SENIOR_TG))["store_id"] == store_id)
    check("куратор без магазина", (await users.get(CURATOR_TG))["store_id"] is None)

    # --- жалоба: новая
    cid = await complaints.create(tester_id, CUSTOMER_TG, "empty", "совсем пустой", "photo123")
    c = await complaints.get_with_context(cid)
    check("жалоба создана со статусом new", c["status"] == "new" and c["store_name"] == "Тест-магазин")

    # --- матрица прав: новая жалоба
    check("консультант: взять, без отклонения",
          perms_of("consultant", STAFF_TG, store_id, c) == {"take"})
    check("старший своего магазина: взять + отклонить",
          perms_of("senior", SENIOR_TG, store_id, c) == {"take", "reject"})
    check("старший чужого магазина: нет прав",
          perms_of("senior", SENIOR_TG, other_store_id, c) == set())
    check("куратор: взять + отклонить", perms_of("curator", CURATOR_TG, None, c) == {"take", "reject"})
    check("аналитик: только просмотр", perms_of("analyst", ANALYST_TG, None, c) == set())

    # --- отклонение (только senior/curator)
    await complaints.reject(cid, SENIOR_TG, "тестер на месте")
    c = await complaints.get_with_context(cid)
    check("жалоба отклонена старшим", c["status"] == "rejected" and c["reject_reason"] == "тестер на месте")
    check("карточка показывает отклонение", "Отклонена" in complaints.card(c) and "тестер на месте" in complaints.card(c))
    check("отклонённая не в списке открытых", await complaints.open_for_store(store_id) == [])
    check("после отклонения прав нет", perms_of("senior", SENIOR_TG, store_id, c) == set())

    # --- решение консультантом + очередь выплат
    cid2 = await complaints.create(tester_id, CUSTOMER_TG, "dirty", "", None)
    await complaints.take(cid2, STAFF_TG)
    c2 = await complaints.get_with_context(cid2)
    check("в работе: консультант может решить",
          perms_of("consultant", STAFF_TG, store_id, c2) == {"resolve"})
    check("в работе: старший может отклонить",
          "reject" in perms_of("senior", SENIOR_TG, store_id, c2))
    await complaints.resolve(cid2, STAFF_TG, "помыл флакон")
    c2 = await complaints.get_with_context(cid2)
    check("решена консультантом, ждёт подтверждения", c2["status"] == "resolved" and c2["payout_status"] == "")

    # --- четырёх глаз: кто закрыл — не подтверждает
    check("консультант-решатель не подтверждает выплату",
          perms_of("consultant", STAFF_TG, store_id, c2) == set())
    check("старший подтверждает жалобу, закрытую консультантом",
          perms_of("senior", SENIOR_TG, store_id, c2) == {"confirm"})
    check("куратор подтверждает жалобу, закрытую консультантом",
          perms_of("curator", CURATOR_TG, None, c2) == {"confirm"})
    check("старший чужого магазина не подтверждает",
          perms_of("senior", SENIOR_TG, other_store_id, c2) == set())

    # --- если закрыл старший: подтверждает только куратор
    cid3 = await complaints.create(tester_id, CUSTOMER_TG, "broken", "не пшикает", None)
    await complaints.resolve(cid3, SENIOR_TG, "заменил тестер")
    c3 = await complaints.get_with_context(cid3)
    check("закрыто старшим: сам себе не подтверждает",
          perms_of("senior", SENIOR_TG, store_id, c3) == set())
    check("закрыто старшим: другой старший не подтверждает (правило куратора)",
          perms_of("curator", CURATOR_TG, None, c3) == {"confirm"})
    check("закрыто старшим: консультант не подтверждает",
          perms_of("consultant", STAFF_TG, store_id, c3) == set())

    # --- подтверждение и выплата
    queue = await complaints.payout_queue(store_id)
    check("очередь выплат содержит обе решённые", {q["id"] for q in queue} == {cid2, cid3})
    await complaints.confirm_payout(cid2, SENIOR_TG)
    c2 = await complaints.get_with_context(cid2)
    check("выплата подтверждена старшим", c2["payout_status"] == "confirmed")
    check("подтвердившая кнопка больше не у старшего",
          perms_of("senior", SENIOR_TG, store_id, c2) == set())
    check("куратор отмечает «выплачено»", perms_of("curator", CURATOR_TG, None, c2) == {"paid"})
    await complaints.mark_paid(cid2, CURATOR_TG)
    c2 = await complaints.get_with_context(cid2)
    check("выплачено, прав больше нет", c2["payout_status"] == "paid"
          and perms_of("curator", CURATOR_TG, None, c2) == set())
    card2 = complaints.card(c2)
    check("карточка показывает выплату", "Выплачено" in card2 and "Куратор Тестов" in card2)
    remaining = await complaints.payout_queue(store_id)
    check("в очереди осталась одна (закрытая старшим)", [q["id"] for q in remaining] == [cid3])

    # --- дневной лимит бонусов: 50 б. покупателю в день
    LIM_CUSTOMER = 998
    cid4 = await complaints.create(tester_id, LIM_CUSTOMER, "empty", "", None)
    await complaints.resolve(cid4, STAFF_TG, "")
    c4 = await complaints.get_with_context(cid4)
    check("лимит не достигнут: подтверждение доступно",
          "confirm" in perms_of("curator", CURATOR_TG, None, c4))
    await complaints.confirm_payout(cid4, CURATOR_TG)

    cid5 = await complaints.create(tester_id, LIM_CUSTOMER, "dirty", "", None)
    await complaints.resolve(cid5, STAFF_TG, "")
    c5 = await complaints.get_with_context(cid5)
    check("второе подтверждение тому же покупателю блокируется (лимит дня)",
          perms_of("curator", CURATOR_TG, None, c5) == set()
          and complaints.payout_limit_reached(c5))
    check("старшему тоже блокируется по лимиту",
          perms_of("senior", SENIOR_TG, store_id, c5) == set())
    check("карточка поясняет лимит", "Дневной лимит" in complaints.card(c5))

    cid6 = await complaints.create(tester_id, 999, "broken", "", None)
    await complaints.resolve(cid6, STAFF_TG, "")
    c6 = await complaints.get_with_context(cid6)
    check("другому покупателю подтверждение доступно",
          "confirm" in perms_of("curator", CURATOR_TG, None, c6))

    # --- бонусы покупателя (личный кабинет)
    stats = await complaints.customer_stats(CUSTOMER_TG)
    check("покупатель видит выплаченные 50 б.", "Выплачено всего: 50 б." in stats)
    check("есть жалоба в ожидании подтверждения", "Ожидают подтверждения: 1" in stats)
    check("заработок за сегодня учтён", "Заработано сегодня: 50 б." in stats)
    check("история жалоб показана", "Последние жалобы" in stats and "Dior" in stats)
    check("лимит описан", "Лимит: 50 б. в день" in stats)
    empty_stats = await complaints.customer_stats(123456)
    check("покупатель без жалоб видит нули",
          "Выплачено всего: 0 б." in empty_stats and "Жалоб пока нет" in empty_stats)

    # --- маршрутизация уведомлений
    staff = await notifier.store_staff_ids(store_id)
    check("персонал магазина: консультант + старший", staff == {STAFF_TG, SENIOR_TG})
    check("кураторы в глобальном списке", CURATOR_TG in await notifier.global_role_ids("curator"))
    check("страховка: админы из БД и .env", ADMIN_TG in await notifier.fallback_admin_ids())
    check("сводки обходов идут старшим", SENIOR_TG in {u["tg_id"] for u in await users.store_seniors(store_id)})

    # --- недельный отчёт
    report = await reports.weekly_report()
    check("отчёт содержит магазин", "Тест-магазин" in report)
    check("отчёт содержит бюджет бонусов", "Бюджет бонусов" in report and "50 б." in report)
    check("отчёт содержит проверки старших", "проверки старших" in report)

    # --- обход (консультант)
    checkup_id = await checkups.create(STAFF_TG, store_id)
    check("обход сегодня зафиксирован", await checkups.has_today(STAFF_TG, store_id))
    for status in ("ok", "ok", "replaced", "empty", "skipped"):
        await checkups.add_item(checkup_id, tester_id, status)
    await checkups.finish(checkup_id)
    summary = await checkups.summary(checkup_id)
    check("сводка обхода корректна", "Всего осмотрено: 5" in summary and "Норма: 2" in summary)

    # --- QR
    link = qr.deep_link("test_bot", code)
    check("deep link сформирован", link == f"https://t.me/test_bot?start=c-{code}")
    png = qr.qr_png_bytes(link)
    check("PNG не пустой и валидный", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 500)
    store = await db.fetchone("SELECT * FROM stores WHERE id = ?", (store_id,))
    testers = await db.fetchall("SELECT * FROM testers WHERE store_id = ?", (store_id,))
    zip_bytes = qr.store_zip(store, testers, "test_bot")
    zf = zipfile.ZipFile(io.BytesIO(zip_bytes))
    check("ZIP валиден и содержит файлы",
          zf.testzip() is None and f"{code}.png" in zf.namelist() and "labels.txt" in zf.namelist())
    html_doc = qr.printable_html(store, testers, "test_bot")
    check("печатный HTML содержит QR и этикетки",
          "base64," in html_doc and "Dior" in html_doc and code in html_doc)
    seen = set()
    dup = False
    for _ in range(200):
        c4 = qr.gen_tester_code()
        if c4 in seen:
            dup = True
        seen.add(c4)
    check("генерация кодов без коллизий (200 шт.)", not dup)

    print("\nВсе проверки пройдены ✅")


async def main() -> None:
    await db.init()
    try:
        await run_checks()
    finally:
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    finally:
        if os.path.exists("smoke_test.db"):
            try:
                os.remove("smoke_test.db")
            except PermissionError:
                print("⚠️ Не удалось удалить smoke_test.db (файл занят) — удалите вручную.")
