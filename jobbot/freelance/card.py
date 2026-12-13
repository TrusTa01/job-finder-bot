"""The Telegram card of a freelance order, as HTML (bold headings, emoji, the bid in a block that copies with one tap).
Pure formatting, no config and no network, so it can be tested. Every piece of text that came from outside is escaped."""
import json
from html import escape

EXCHANGE_LABELS = {"kwork": "Kwork"}
ORDER_KINDS = {"mobile": "мобильное приложение", "bot": "бот или Mini App", "web": "веб", "other": "другое"}
ORDER_FITS = {"yes": "🟢 Подходит", "maybe": "🟡 Подходит частично"}


def _e(value) -> str:
    return escape(str(value or ""), quote=False)


def money(value: int) -> str:
    return f"{value:,}".replace(",", " ")


def _col(row, name):
    """A column that older rows (and test rows) may not have."""
    return row[name] if name in row.keys() else None


def _form_tasks(row) -> list:
    """The bid form's tasks [(name, price)]; empty when the order is paid in one go or the row is older than them."""
    try:
        return [(str(n), int(p)) for n, p in json.loads(_col(row, "form_tasks") or "[]")]
    except (ValueError, TypeError):
        return []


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
    out += [f"🛒 <b>{_e(exchange)}</b>" + (f" · {_e(kind)}" if kind else ""), f"<b>{_e(row['title'])}</b>"]
    out += [f"<i>{_e(_col(row, 'about'))}</i>"] if _col(row, "about") else []
    out.append("")
    facts = [f"💵 бюджет заказчика {money(row['budget'])} ₽" if row["budget"] else "💵 бюджет не указан"]
    facts += [f"⏱ срок {row['days']} дн."] if row["days"] else []
    facts += [f"👤 {_e(row['customer'])}"] if row["customer"] else []
    facts += [f"📨 предложений {_col(row, 'offers')}"] if _col(row, "offers") else []
    out.append(" · ".join(facts))
    out += ["", f"{ORDER_FITS.get(row['fit'], _e(row['fit']))}" + (f": {_e(row['reason'])}" if row["reason"] else "")]
    if row["flag"]:
        out += ["", f"⚠️ <b>Внимание:</b> {_e(row['flag'])}"]
    if row["attach_note"]:
        out += ["", f"📎 <b>Файлы заказчика:</b> {_e(row['attach_note'])}"]
    if row["price_min"]:
        out += ["", f"💰 <b>Вилка:</b> {money(row['price_min'])} - {money(row['price_max'])} ₽ "
                    f"<i>(оценка {row['hours_min']:g}-{row['hours_max']:g} ч, {_e(_price_note(row)) or 'по формуле'}, проверьте)</i>"]
    if _col(row, "form_price"):
        form = f"стоимость {money(row['form_price'])} ₽" + (f" · срок {row['form_days']} дн." if _col(row, "form_days") else "")
        out += ["", f"📝 <b>В форму {_e(exchange)}:</b> {form}" + (f" <i>({_e(row['form_note'])})</i>" if _col(row, "form_note") else "")]
        out += [f"🏷 Название заказа: <code>{_e(row['form_title'])}</code>"] if _col(row, "form_title") else []
        tasks = _form_tasks(row)
        out += [f"💳 Оплата: по мере выполнения задач"] + [f"{i}. {_e(name)} · {money(price)} ₽" for i, (name, price) in enumerate(tasks, 1)] \
            if tasks else ["💳 Оплата: целиком, когда заказ выполнен"]
    if details and row["hidden"]:
        items = [x.strip() for x in str(row["hidden"]).split(";") if x.strip()]
        out += ["", "🧩 <b>Может понадобиться дополнительно:</b>"] + [f"• {_e(x)}" for x in items]
    if row["bid"]:
        out += ["", "✍️ <b>Предложение</b> <i>(нажмите на текст, чтобы скопировать)</i>", f"<pre>{_e(row['bid'])}</pre>"]
    out += ["", f"🔗 {_e(row['url'])}"]
    return "\n".join(out)
