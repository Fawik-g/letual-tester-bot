"""Пользователи: роли, привязка к магазину, инвайт-коды."""
import db
from config import admin_ids

ROLE_CONSULTANT = "consultant"
ROLE_SENIOR = "senior"
ROLE_CURATOR = "curator"
ROLE_ADMIN = "admin"
ROLE_ANALYST = "analyst"
ROLE_CUSTOMER = "customer"


async def upsert(tg_id: int, full_name: str, username: str | None) -> None:
    """Создать/обновить профиль, не затирая роль и магазин.
    Админам из ADMIN_IDS сразу проставляется роль admin."""
    username = username or ""
    if tg_id in admin_ids():
        await db.execute(
            """INSERT INTO users (tg_id, full_name, username, role)
               VALUES (?, ?, ?, 'admin')
               ON CONFLICT(tg_id) DO UPDATE
               SET full_name = excluded.full_name,
                   username = excluded.username,
                   role = 'admin'""",
            (tg_id, full_name, username),
        )
    else:
        await db.execute(
            """INSERT INTO users (tg_id, full_name, username)
               VALUES (?, ?, ?)
               ON CONFLICT(tg_id) DO UPDATE
               SET full_name = excluded.full_name,
                   username = excluded.username""",
            (tg_id, full_name, username),
        )


async def get(tg_id: int) -> dict | None:
    return await db.fetchone("SELECT * FROM users WHERE tg_id = ?", (tg_id,))


def is_admin(user: dict | None, tg_id: int) -> bool:
    return bool(user and user["role"] == ROLE_ADMIN) or tg_id in admin_ids()


def role(user: dict | None) -> str:
    return user["role"] if user else ROLE_CUSTOMER


async def store_consultants(store_id: int) -> list[dict]:
    return await db.fetchall(
        "SELECT tg_id, full_name, username FROM users "
        "WHERE role = ? AND store_id = ? ORDER BY full_name",
        (ROLE_CONSULTANT, store_id),
    )


async def store_seniors(store_id: int) -> list[dict]:
    return await db.fetchall(
        "SELECT tg_id, full_name, username FROM users "
        "WHERE role = ? AND store_id = ? ORDER BY full_name",
        (ROLE_SENIOR, store_id),
    )


async def by_role(role_name: str) -> list[dict]:
    return await db.fetchall(
        "SELECT tg_id, full_name, username FROM users WHERE role = ? ORDER BY full_name",
        (role_name,),
    )


# Короткие алиасы для читаемости
async def curators() -> list[dict]:
    return await by_role(ROLE_CURATOR)


async def analysts() -> list[dict]:
    return await by_role(ROLE_ANALYST)


async def db_admins() -> list[dict]:
    return await by_role(ROLE_ADMIN)


async def find_invite(code: str) -> dict | None:
    """Инвайт-код с названием магазина (вход консультантов)."""
    return await db.fetchone(
        """SELECT i.*, s.name AS store_name
           FROM invite_codes i
           JOIN stores s ON s.id = i.store_id
           WHERE UPPER(i.code) = UPPER(?) AND i.is_active = 1""",
        (code.strip(),),
    )


async def set_consultant(tg_id: int, store_id: int) -> None:
    await db.execute(
        "UPDATE users SET role = ?, store_id = ? WHERE tg_id = ?",
        (ROLE_CONSULTANT, store_id, tg_id),
    )


async def promote(tg_id: int, role_name: str, store_id: int | None = None,
                  full_name: str = "", username: str | None = None) -> None:
    """Назначить роль (создать профиль, если человек ещё не открывал бота)."""
    if await get(tg_id):
        if store_id is not None:
            await db.execute(
                "UPDATE users SET role = ?, store_id = ? WHERE tg_id = ?",
                (role_name, store_id, tg_id),
            )
        else:
            await db.execute(
                "UPDATE users SET role = ?, store_id = NULL WHERE tg_id = ?",
                (role_name, tg_id),
            )
    else:
        await db.execute(
            "INSERT INTO users (tg_id, full_name, username, role, store_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (tg_id, full_name or f"ID {tg_id}", username or "", role_name, store_id),
        )


async def demote_to_customer(tg_id: int) -> None:
    """Снять роль — человек снова просто покупатель."""
    await db.execute(
        "UPDATE users SET role = ?, store_id = NULL WHERE tg_id = ?",
        (ROLE_CUSTOMER, tg_id),
    )
