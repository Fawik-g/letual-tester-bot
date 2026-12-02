"""Общие текстовые константы и статусы."""

# Роли
ROLE_LABELS = {
    "customer": "👤 Покупатель",
    "consultant": "🧑‍💼 Консультант",
    "senior": "⭐️ Старший по магазину",
    "curator": "🎖 Куратор",
    "admin": "🛠 Админ",
    "analyst": "📈 Аналитик",
}
STAFF_ROLES = ("consultant", "senior", "curator")     # с жалобами работают
CHECKUP_ROLES = ("consultant", "senior")              # обход/проверка тестеров
READER_ROLES = ("analyst",)                           # просмотр жалоб без кнопок
COMPLAINT_VIEW_ROLES = STAFF_ROLES + READER_ROLES
BONUS_AMOUNT = 50                                     # бонусов за подтверждённую жалобу

# Типы проблем в жалобе покупателя
ISSUE_LABELS = {
    "empty": "🕳 Пустой",
    "dirty": "🧴 Загрязнён / неаккуратен",
    "broken": "🔧 Не работает помпа/распылитель",
    "spoiled": "🤢 Испорчен (запах/цвет)",
    "missing": "❓ Нет на месте",
    "other": "✏️ Другое",
}
ISSUE_TYPES = list(ISSUE_LABELS)

# Типы проблем при обходе (подменю «Проблема»)
PROBLEM_LABELS = {
    "empty": "🕳 Пустой",
    "dirty": "🧴 Загрязнён",
    "broken": "🔧 Сломан",
    "missing": "❓ Нет на месте",
}
PROBLEM_TYPES = list(PROBLEM_LABELS)

# Статусы осмотра тестера при обходе
CHECK_LABELS = {
    "ok": "✅ Норма",
    "replaced": "🔄 Тестер заменён",
    "empty": "🕳 Пустой",
    "dirty": "🧴 Загрязнён",
    "broken": "🔧 Сломан",
    "missing": "❓ Нет на месте",
    "skipped": "⏭ Пропущен",
}
PROBLEM_STATUSES = ("empty", "dirty", "broken", "missing")

# Статусы жалоб
COMPLAINT_STATUS = {
    "new": "🆕 Новая",
    "in_progress": "⏳ В работе",
    "resolved": "✅ Решена",
    "rejected": "🚫 Отклонена",
}

# Статусы выплаты бонуса
PAYOUT_LABELS = {
    "": "💸 Ожидает подтверждения выплаты",
    "confirmed": f"💵 Выплата подтверждена (к выплате: {BONUS_AMOUNT} б.)",
    "paid": "💰 Выплачено",
}
