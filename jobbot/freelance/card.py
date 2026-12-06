"""The Telegram card of a freelance order, as HTML (bold headings, emoji). The bid is not in the card: it goes as its own plain
message right under it (order_texts, notify.send_texts), so it copies and pastes as plain text. Pure formatting, no config and no network, so it can be tested. Every piece of text that came from outside is escaped."""
from html import escape

EXCHANGE_LABELS = {"kwork": "Kwork"}
ORDER_KINDS = {"mobile": "мобильное приложение", "bot": "бот или Mini App", "web": "веб", "other": "другое"}
ORDER_FITS = {"yes": "🟢 Подходит", "maybe": "🟡 Возможно"}


def _e(value) -> str:
    return escape(str(value or ""), quote=False)


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def format_order(row, returned: bool = False) -> str:
    """HTML for send_card(..., parse_mode="HTML"). The bid itself is a separate plain message (order_texts)."""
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
                    f"<i>(оценка {row['hours_min']:g}-{row['hours_max']:g} ч, по формуле, проверьте)</i>"]
    if row["hidden"]:
        items = [x.strip() for x in str(row["hidden"]).split(";") if x.strip()]
        out += ["", "🧩 <b>Может понадобиться дополнительно:</b>"] + [f"• {_e(x)}" for x in items]
    if row["question"]:
        out += ["", f"❓ <b>Вопрос заказчику:</b> {_e(row['question'])}"]
    if row["bid"]:
        out += ["", "✍️ <b>Предложение</b> <i>(отдельным сообщением ниже, копируется как обычный текст)</i>"]
    out += ["", f"🔗 {_e(row['url'])}"]
    return "\n".join(out)


def order_texts(row) -> list[str]:
    """The texts that go under the card: the bid."""
    return [row["bid"]] if row["bid"] and str(row["bid"]).strip() else []
