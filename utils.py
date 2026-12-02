"""UI-хелперы."""
import logging

from aiogram.exceptions import TelegramBadRequest

log = logging.getLogger(__name__)


async def smart_edit(message, text: str, markup=None, photo: str | None = None):
    """Отредактировать сообщение бота на месте; при неудаче — отправить новое.

    Сообщения пользователя не редактируются (нельзя) — сразу отправляется новое.
    Для карточек с фото: текстовое сообщение нельзя превратить в фото — новое.
    """
    if message is None:
        return None
    editable = bool(getattr(message, "from_user", None) and message.from_user.is_bot)

    if editable and photo is None:
        try:
            if getattr(message, "photo", None):
                await message.edit_caption(caption=text, reply_markup=markup)
            else:
                await message.edit_text(text, reply_markup=markup)
            return message
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return message  # контент не изменился — не дублируем
            log.debug("edit не удался, отправляю новым сообщением: %s", e)
        except Exception as e:
            log.debug("edit не удался, отправляю новым сообщением: %s", e)

    try:
        if photo:
            return await message.answer_photo(photo, caption=text, reply_markup=markup)
        return await message.answer(text, reply_markup=markup)
    except Exception as e:
        log.warning("Не удалось доставить сообщение: %s", e)
        return None
