"""The owner's own question about a card: a reply that starts with «бот». Collects what the card's text was written from."""
import re

from . import candidates, hh, llm
from .freelance import conf as freelance_conf
from .freelance import prompts

# «бот», but not «ботом» or «бот-помощник»: dictation may or may not put a comma after it
BOT_WORD = re.compile(r"\s*бот(?![\w-])[\s,.:;!?-]*", re.I)


def owner_question(text: str) -> str | None:
    """The question after the word «бот», or None when the reply is not addressed to the bot."""
    match = BOT_WORD.match(text or "")
    return text[match.end():].strip() if match else None


def card_row(db, message_id) -> tuple[str | None, object]:
    """(table, row) of the card sent as this Telegram message, or (None, None)."""
    for table in ("orders", "vacancies", "targets"):
        row = db.execute(f"SELECT * FROM {table} WHERE message_id=?", (message_id,)).fetchone()
        if row:
            return table, row
    return None, None


def _fields(row, names: tuple) -> str:
    return "\n".join(f"{label}: {row[name]}" for name, label in names if row[name] not in (None, ""))


def context(db, card: dict) -> tuple[str | None, str, str]:
    """(profile, materials, rules of writing) for the card the owner replied to."""
    table, row = card_row(db, card.get("message_id"))
    shown = f"КАРТОЧКА, КАК ОНА ПОКАЗАНА:\n{llm.clean_text(card.get('text') or '')[:4000]}"
    if table == "orders":
        order = dict(row)
        research = order.get("research")
        note = ("не сохранялась, карточка старая" if research is None else
                llm.clean_text(research)[:5000] if research else "поиска не было или он ничего не дал")
        materials = "\n\n".join((
            f"ЗАКАЗ:\n{llm._order_text(order)}",
            "ОЦЕНКА БОТА:\n" + _fields(row, (("kind", "Тип"), ("reason", "Почему подходит"), ("hours_min", "Часы от"), ("hours_max", "Часы до"),
                                            ("price_min", "Цена от"), ("price_max", "Цена до"), ("price_note", "Как получена цена"),
                                            ("hidden", "Не входит в цену"), ("question", "Вопросы заказчику"), ("flag", "Пометки"))),
            f"СПРАВКА ИЗ ПОИСКА:\n{note}",
            f"НАПИСАННЫЙ ОТКЛИК:\n{order.get('bid') or ''}",
            shown))
        return freelance_conf.load_profile(), materials, prompts.get("freelance_bid", llm.PROMPTS)
    profile = candidates.load_profile()
    if table == "vacancies":
        description = hh.load_cache().get(row["id"]) or row["snippet"] or "не сохранилось"
        materials = "\n\n".join((
            "ВАКАНСИЯ:\n" + _fields(row, (("name", "Название"), ("employer", "Компания"), ("reason", "Почему подходит"), ("issue", "Что смущает"))),
            f"ОПИСАНИЕ ВАКАНСИИ:\n{' '.join(llm.clean_text(description).split())[:3500]}",
            f"НАПИСАННОЕ ПИСЬМО:\n{row['letter'] or ''}",
            shown))
        return profile, materials, llm.DM_SYSTEM if str(row["id"]).startswith("tg:") else llm.LETTER_SYSTEM
    if table == "targets":
        materials = "\n\n".join((
            "КОМПАНИЯ:\n" + _fields(row, (("name", "Название"), ("kind", "Тип"), ("stack_hint", "Чем занимается"), ("summary", "О компании"))),
            f"НАПИСАННОЕ СООБЩЕНИЕ:\n{row['pitch'] or ''}",
            f"НАПИСАННОЕ ПИСЬМО НА ПОЧТУ:\n{row['mail_pitch'] or ''}",
            shown))
        return profile, materials, llm.PITCH_SYSTEM if row["pitch"] else llm.PITCH_EMAIL_SYSTEM
    return profile, shown, ""
