"""Фоновые задачи: ежедневное напоминание про обход и недельный отчёт кураторам."""
import asyncio
import logging
from datetime import datetime

from aiogram import Bot

import db
import services.checkups as checkups
import services.reports as reports
import services.users as users
from config import REMINDER_TIME, WEEKLY_REPORT_DAY, WEEKLY_REPORT_TIME

log = logging.getLogger(__name__)

_loop_sleep = 30  # секунд


def _parse_hhmm(value: str) -> tuple[int, int]:
    try:
        hh, mm = value.split(":")
        return int(hh), int(mm)
    except ValueError:
        log.warning("%r не в формате ЧЧ:ММ", value)
        return -1, -1


def _tick_key(now: datetime) -> str:
    """Уникальный ключ срабатывания (день + час:минута) — защита от повторов."""
    return f"{now.date().isoformat()} {now.hour:02d}:{now.minute:02d}"


async def daily_reminder(bot: Bot, fired: set[str]) -> None:
    """Напоминание консультантам, у которых ещё нет обхода сегодня."""
    hh, mm = _parse_hhmm(REMINDER_TIME)
    if (hh, mm) == (-1, -1) or _tick_key(datetime.now()) in fired:
        return
    now = datetime.now()
    if (now.hour, now.minute) != (hh, mm):
        return
    fired.add(_tick_key(now))
    for e in await db.fetchall("SELECT tg_id, store_id FROM users WHERE role = 'consultant'"):
        if not e["store_id"] or await checkups.has_today(e["tg_id"], e["store_id"]):
            continue
        try:
            await bot.send_message(
                e["tg_id"],
                "🚶 Доброе утро! Напоминаем: сегодня нужно пройти обход тестеров.\n"
                "Меню → «Начать обход» или /menu",
            )
        except Exception as err:
            log.warning("Напоминание не доставлено %s: %s", e["tg_id"], err)


async def weekly_report(bot: Bot, fired: set[str]) -> None:
    """Недельный отчёт всем кураторам (по умолчанию понедельник 09:00)."""
    hh, mm = _parse_hhmm(WEEKLY_REPORT_TIME)
    if (hh, mm) == (-1, -1) or _tick_key(datetime.now()) in fired:
        return
    now = datetime.now()
    if now.weekday() != WEEKLY_REPORT_DAY or (now.hour, now.minute) != (hh, mm):
        return
    fired.add(_tick_key(now))
    curators = await users.curators()
    if not curators:
        log.info("Недельный отчёт не отправлен: кураторы не назначены")
        return
    text = await reports.weekly_report()
    for c in curators:
        try:
            await bot.send_message(c["tg_id"], text)
        except Exception as err:
            log.warning("Отчёт не доставлен %s: %s", c["tg_id"], err)


async def scheduler_loop(bot: Bot) -> None:
    fired: set[str] = set()
    while True:
        now = datetime.now()
        if len(fired) > 200:  # защита от роста набора ключей
            fired = {k for k in fired if k.startswith(now.date().isoformat())}
        try:
            await daily_reminder(bot, fired)
            await weekly_report(bot, fired)
        except Exception:
            log.exception("Ошибка в планировщике")
        await asyncio.sleep(_loop_sleep)
