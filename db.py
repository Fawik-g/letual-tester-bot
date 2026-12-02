"""Единое подключение к SQLite (aiosqlite) и простые хелперы."""
from pathlib import Path

import aiosqlite

from config import DB_PATH

_SCHEMA = Path(__file__).with_name("schema.sql").read_text(encoding="utf-8")

# Колонки, добавленные после первого релиза: добавляются к существующим таблицам.
_ADDED_COLUMNS = {
    "complaints": [
        ("rejected_by", "INTEGER REFERENCES users(tg_id)"),
        ("rejected_at", "TEXT"),
        ("reject_reason", "TEXT NOT NULL DEFAULT ''"),
        ("payout_status", "TEXT NOT NULL DEFAULT ''"),
        ("payout_confirmed_by", "INTEGER REFERENCES users(tg_id)"),
        ("payout_confirmed_at", "TEXT"),
        ("payout_paid_by", "INTEGER REFERENCES users(tg_id)"),
        ("payout_paid_at", "TEXT"),
    ],
}

_conn: aiosqlite.Connection | None = None


async def init() -> aiosqlite.Connection:
    """Открыть соединение, создать таблицы и применить миграции."""
    global _conn
    _conn = await aiosqlite.connect(DB_PATH)
    _conn.row_factory = aiosqlite.Row
    await _conn.execute("PRAGMA foreign_keys = ON")
    await _conn.executescript(_SCHEMA)
    await _migrate()
    await _conn.commit()
    return _conn


async def _migrate() -> None:
    """Добавить отсутствующие колонки; переименовать роль employee → consultant."""
    for table, columns in _ADDED_COLUMNS.items():
        async with _conn.execute(f"PRAGMA table_info({table})") as cur:
            existing = {row[1] for row in await cur.fetchall()}
        for name, decl in columns:
            if name not in existing:
                await _conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")
    async with _conn.execute("PRAGMA table_info(users)") as cur:
        user_cols = {row[1] for row in await cur.fetchall()}
    if "role" in user_cols:
        await _conn.execute("UPDATE users SET role = 'consultant' WHERE role = 'employee'")


def conn() -> aiosqlite.Connection:
    if _conn is None:
        raise RuntimeError("База не инициализирована: сначала вызовите db.init()")
    return _conn


async def fetchall(query: str, params: tuple = ()) -> list[dict]:
    async with conn().execute(query, params) as cur:
        rows = await cur.fetchall()
    return [dict(r) for r in rows]


async def fetchone(query: str, params: tuple = ()) -> dict | None:
    async with conn().execute(query, params) as cur:
        row = await cur.fetchone()
    return dict(row) if row else None


async def execute(query: str, params: tuple = ()) -> int:
    """Выполнить запрос и вернуть lastrowid."""
    cur = await conn().execute(query, params)
    await _conn.commit()
    return cur.lastrowid


async def close() -> None:
    """Закрыть соединение (поток aiosqlite не daemon — без этого процесс не завершится)."""
    global _conn
    if _conn is not None:
        await _conn.close()
        _conn = None
