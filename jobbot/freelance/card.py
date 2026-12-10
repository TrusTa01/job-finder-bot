"""The Telegram card of a freelance order, as HTML (bold headings, emoji, the bid in a block that copies with one tap).
Pure formatting, no config and no network, so it can be tested. Every piece of text that came from outside is escaped."""
from html import escape

EXCHANGE_LABELS = {"kwork": "Kwork"}
ORDER_KINDS = {"mobile": "мобильное приложение", "bot": "бот или Mini App", "web": "веб", "other": "другое"}
ORDER_FITS = {"yes": "🟢 Подходит", "maybe": "🟡 Подходит частично"}


def _e(value) -> str:
    return escape(str(value or ""), quote=False)


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _price_note(row) -> str:
    """How the range was made, when it came down from the formula (older rows have no such column)."""
    return (row["price_note"] or "") if "price_note" in row.keys() else ""


FIT_LIMIT = 3900  # Telegram sends up to 4096; a longer card goes as plain text and the one-tap copy of the bid is lost


def format_order(row, returned: bool = False) -> str:
    """The card; when it is too long for one message, without the questions and extras (the bid repeats them)."""
    text = _format(row, returned, details=True)
    return text if len(text) <= FIT_LIMIT else _format(row, returned, details=False)


def _format(row, returned: bool, details: bool) -> str:
    """HTML for send_card(..., parse_mode="HTML"). The bid goes in <pre>: one tap copies it, so it can be pasted into the exchange."""
    exchange = EXCHANGE_LABELS.get(row["exchange"], row["exchange"])
    kind = ORDER_KINDS.get(row["kind"], row["kind"] or "")
    out = []
    if returned:
        out += ["↩️ <i>Вы отложили этот заказ, возвращаю карточку.</i>", ""]
    out += [f"🛒 <b>{_e(exchange)}</b>" + (f" · {_e(kind)}" if kind else ""), f"<b>{_e(row['title'])}</b>", ""]
    facts = [f"💵 бюджет заказчика {money(row['budget'])} ₽" if row["budget"] else "💵 бюджет не указан"]
    facts += [f"⏱ срок {row['days']} дн."] if row["days"] else []
    facts += [f"👤 {_e(row['customer'])}"] if row["customer"] else []
    out.append(" · ".join(facts))
    out += ["", f"{ORDER_FITS.get(row['fit'], _e(row['fit']))}" + (f": {_e(row['reason'])}" if row["reason"] else "")]
    if row["flag"]:
        out += ["", f"⚠️ <b>Внимание:</b> {_e(row['flag'])}"]
    if row["attach_note"]:
        out += ["", f"📎 <b>Файлы заказчика:</b> {_e(row['attach_note'])}"]
    if row["price_min"]:
        out += ["", f"💰 <b>Вилка:</b> {money(row['price_min'])} - {money(row['price_max'])} ₽ "
                    f"<i>(оценка {row['hours_min']:g}-{row['hours_max']:g} ч, {_e(_price_note(row)) or 'по формуле'}, проверьте)</i>"]
    if details and row["hidden"]:
        items = [x.strip() for x in str(row["hidden"]).split(";") if x.strip()]
        out += ["", "🧩 <b>Может понадобиться дополнительно:</b>"] + [f"• {_e(x)}" for x in items]
    if details and row["question"]:
        items = [x.strip() for x in str(row["question"]).split(chr(10)) if x.strip()]
        out += ["", f"❓ <b>Вопрос заказчику:</b> {_e(items[0])}"] if len(items) == 1 else \
               ["", "❓ <b>Вопросы заказчику:</b>"] + [f"{i}. {_e(x)}" for i, x in enumerate(items, 1)]
    if row["bid"]:
        out += ["", "✍️ <b>Предложение</b> <i>(нажмите на текст, чтобы скопировать)</i>", f"<pre>{_e(row['bid'])}</pre>"]
    out += ["", f"🔗 {_e(row['url'])}"]
    return "\n".join(out)
