"""Telegram reports through a proxy (api.telegram.org is blocked from Russian IPs)."""
import html
import re
import time

import requests

from . import cards, settings, store
from .filters import CFG, resume_checklist

STACK_WORD = CFG.get("stack_word") or "стек"  # the word before the field on the card: стек for IT, сфера for others
FORMAT_NAMES = {"REMOTE": "удалённо", "HYBRID": "гибрид", "ON_SITE": "офис"}
STACK_LABELS = CFG.get("stack_labels") or {}  # config: stack value from the screening prompt -> label on the card
FORM_LABELS = CFG.get("form_labels") or {}  # config: form_answers key -> question label in the card

API = "https://api.telegram.org/bot{token}/{method}"
LIMIT = 4000  # Telegram caps a message at 4096 characters
DISMISS = {"inline_keyboard": [[{"text": "Скрыть ❌", "callback_data": "dismiss"}]]}  # handled by listener.py


def dismiss_button(vacancy_id: str | None) -> dict:
    """The ✕ button; with a vacancy id the listener also records the dismissal in the database."""
    return {"text": "Неинтересно ❌", "callback_data": f"dismiss:{vacancy_id}" if vacancy_id else "dismiss"}


def later_button(vacancy_id: str) -> dict:
    """Позже ⏳: the card comes back after later_days (config outreach.later_days, same as the hidden market)."""
    return {"text": "Позже ⏳", "callback_data": f"later:{vacancy_id}"}


def dismiss_markup(vacancy_id: str | None) -> dict:
    return {"inline_keyboard": [[dismiss_button(vacancy_id)]]}


def applied_label(done: bool) -> str:
    """Button text (done=False) or the mark on a card (done=True), in the candidate's gender (candidate_gender)."""
    female = CFG.get("candidate_gender") == "female"
    if done:
        return "ОТКЛИКНУЛАСЬ ✅" if female else "ОТКЛИКНУЛСЯ ✅"
    return "Откликнулась ✅" if female else "Откликнулся ✅"


def _keyboard(vacancy_id: str | None) -> dict:
    """✕ always; ✅ (applied) only for vacancies. callback_data is capped at 64 bytes by Telegram."""
    if not vacancy_id or len(f"applied:{vacancy_id}".encode()) > 64:
        return DISMISS
    return {"inline_keyboard": [
        [{"text": applied_label(False), "callback_data": f"applied:{vacancy_id}"}, later_button(vacancy_id)],
        [dismiss_button(vacancy_id)],
    ]}


def call_api(method: str, payload: dict) -> dict:
    """Plain Telegram method call (for edits and deletes). Never logs the URL (it contains the bot token)."""
    token = settings.get("TELEGRAM_BOT_TOKEN")
    proxy = settings.telegram_proxy()
    proxies = {"https": proxy, "http": proxy} if proxy else None
    try:
        return requests.post(API.format(token=token, method=method), json=payload, proxies=proxies, timeout=30).json()
    except (requests.RequestException, ValueError):
        return {}


def send(text: str, vacancy_id: str | None = None) -> bool:
    """Send plain text. Returns True on success. Never logs the URL (it contains the bot token)."""
    return send_card(text, vacancy_id) is not None


def send_card(text: str, vacancy_id: str | None = None, markup: dict | None = None, parse_mode: str | None = None) -> int | None:
    """Send a report. Returns the id of its first message (to delete or replace it later), or None on failure.
    markup replaces the default buttons (outreach cards have their own). parse_mode="HTML" sends formatted text; a text longer than
    one message is sent as plain text instead, because a split could cut a tag in two."""
    if parse_mode == "HTML" and len(text) > LIMIT:
        text, parse_mode = html.unescape(re.sub(r"<[^>]+>", "", text)), None
    token, chat = settings.get("TELEGRAM_BOT_TOKEN"), settings.get("TELEGRAM_CHAT_ID")
    proxy = settings.telegram_proxy()
    proxies = {"https": proxy, "http": proxy} if proxy else None
    first_id = None
    token, chat = settings.get("TELEGRAM_BOT_TOKEN"), settings.get("TELEGRAM_CHAT_ID")
    proxy = settings.telegram_proxy()
    proxies = {"https": proxy, "http": proxy} if proxy else None
    for chunk in (text[i : i + LIMIT] for i in range(0, len(text), LIMIT)):
        for attempt in range(2):  # one retry covers short proxy hiccups
            error = ""
            try:
                r = requests.post(
                    API.format(token=token, method="sendMessage"),
                    json={"chat_id": chat, "text": chunk, "disable_web_page_preview": True, "reply_markup": markup or _keyboard(vacancy_id), **({"parse_mode": parse_mode} if parse_mode else {})},
                    proxies=proxies,
                    timeout=30,
                )
                if r.status_code == 200:
                    if first_id is None:
                        first_id = r.json()["result"]["message_id"]
                    break
                error = f"HTTP {r.status_code}"
                if r.status_code == 400 and parse_mode:  # Telegram refused the markup: send the same text plain rather than lose the card
                    chunk, parse_mode = html.unescape(re.sub(r"<[^>]+>", "", chunk)), None
                    continue
                if r.status_code == 429:  # flood control: wait as long as Telegram asks
                    try:
                        wait = int(r.json().get("parameters", {}).get("retry_after", 3))
                    except ValueError:
                        wait = 3
                    time.sleep(wait + 1)
            except requests.RequestException as e:
                error = type(e).__name__
            if attempt == 1:
                print(f"! telegram send failed: {error}")
                return None
            time.sleep(2)
        time.sleep(1.1)  # stay under Telegram's per-chat rate limit when sending a batch
    return first_id


NO_BUTTONS = {"inline_keyboard": []}


def send_texts(db, card_id: int | None, texts: list[str]) -> None:
    """The texts the person copies (letter, message, mail, questionnaire answers) as plain messages right under the card: no code block,
    so they copy and paste as plain text. Their ids are kept in meta under the card's message id, so drop_texts removes them with it."""
    if card_id is None:
        return
    ids = []
    for text in texts:
        if text and text.strip():
            message_id = send_card(text, markup=NO_BUTTONS)  # no parse_mode: the text goes exactly as written
            if message_id is not None:
                ids.append(str(message_id))
    if ids:
        store.set_meta(db, f"texts:{card_id}", ",".join(ids))


def drop_texts(db, card_id) -> None:
    """Delete the text messages of a card that is being removed or replaced (best effort: Telegram refuses old messages)."""
    if not card_id:
        return
    saved = store.get_meta(db, f"texts:{card_id}", "")
    for message_id in filter(str.isdigit, saved.split(",")):
        call_api("deleteMessage", {"chat_id": settings.get("TELEGRAM_CHAT_ID"), "message_id": int(message_id)})
    if saved:
        store.set_meta(db, f"texts:{card_id}", "")


def has_texts(db, card_id) -> bool:
    return bool(card_id and store.get_meta(db, f"texts:{card_id}", ""))


def send_vacancy(db, row, prefix: str = "") -> int | None:
    """A vacancy or channel-post card with its texts under it. Returns the card's message id (None when the card did not go out)."""
    message_id = send_card(prefix + format_vacancy(row), row["id"], parse_mode="HTML")
    send_texts(db, message_id, vacancy_texts(row))
    return message_id


def send_target(db, row, markup: dict, prefix: str = "", **layout) -> int | None:
    """A hidden-market card (layout: reminder, returned) with its texts under it."""
    message_id = send_card(prefix + format_target(row, **layout), markup=markup, parse_mode="HTML")
    send_texts(db, message_id, cards.target_texts(row))
    return message_id


def send_order(db, row, markup: dict, **layout) -> int | None:
    """A freelance order card (layout: returned) with its bid under it."""
    from .freelance import card
    message_id = send_card(format_order(row, **layout), markup=markup, parse_mode="HTML")
    send_texts(db, message_id, card.order_texts(row))
    return message_id


def order_texts(row) -> list[str]:
    from .freelance import card
    return card.order_texts(row)


def vacancy_texts(row) -> list[str]:
    """The texts that go under a vacancy card (the questionnaire answers only when the vacancy has a questionnaire)."""
    if str(row["id"]).startswith("tg:"):
        return cards.telegram_post_texts(row)
    return cards.vacancy_texts(row, ready_answers() if row["has_test"] else "")


def format_telegram_post(row) -> str:
    """A channel post card as HTML (send with parse_mode="HTML"); the layout lives in cards.py."""
    return cards.telegram_post(row, STACK_WORD, STACK_LABELS.get(row["stack"], ""), resume_checklist(row))


CONTACT_TOKENS = {"[TELEGRAM]": "telegram", "[PHONE]": "phone", "[WHATSAPP]": "whatsapp", "[EMAIL]": "email"}
CONTACT_KEYS = ("telegram", "phone", "whatsapp", "email", "mail", "tg")  # contacts come from .env only; form_answers must not carry them


def telegram_link(value: str) -> str:
    """A Telegram contact as a link. .env may hold @name, name, t.me/name or a full link."""
    value = (value or "").strip()
    if not value or value.startswith(("http://", "https://")):
        return value
    return "https://t.me/" + re.sub(r"^(t\.me/)?@?", "", value)


def whatsapp_link(value: str, phone: str = "") -> str:
    """A WhatsApp contact as a link: a full link stays as is, a phone number becomes wa.me/<digits>.
    With no value of its own it falls back to the phone number."""
    value = (value or "").strip() or (phone or "").strip()
    if not value or value.startswith(("http://", "https://")):
        return value
    digits = re.sub(r"\D", "", value)
    return "https://wa.me/" + digits if digits else value


def contacts() -> dict:
    phone = settings.get("APPLY_PHONE")
    return {
        "telegram": telegram_link(settings.get("APPLY_TELEGRAM")),
        "phone": phone,
        "whatsapp": whatsapp_link(settings.get("APPLY_WHATSAPP"), phone),
        "email": settings.get("APPLY_EMAIL"),
    }


def _is_contact_key(key) -> bool:
    return any(c in str(key).lower() for c in CONTACT_KEYS)


def ready_answers(mask: bool = False) -> str:
    """Basic answers (salary, city, experience, contacts), one per line. With mask the contacts are placeholders
    such as [PHONE], so the real values never reach the model; fill_contacts() puts them back."""
    ans = CFG.get("form_answers") or {}
    have = contacts()
    shown = {t: ((t if have[k] else "не указан, напиши «подставьте сами»") if mask else have[k]) for t, k in CONTACT_TOKENS.items()}
    pairs = [
        ("Желаемая оплата", ans.get("salary")),
        ("Город", ans.get("city")),
        *[(FORM_LABELS.get(key, key), value) for key, value in ans.items() if key not in ("salary", "city") and not _is_contact_key(key) and isinstance(value, (str, int, float))],
        ("Telegram", shown["[TELEGRAM]"]),
        ("Телефон", shown["[PHONE]"]),
        ("WhatsApp (можно писать)", shown["[WHATSAPP]"]),
        ("Почта", shown["[EMAIL]"]),
    ]
    return chr(10).join(f"{k}: {v}" for k, v in pairs if v)


def fill_contacts(text: str) -> str:
    """Replace the contact placeholders in the model's answer with the real values from .env."""
    have = contacts()
    for token, key in CONTACT_TOKENS.items():
        name = token.strip("[]")
        text = re.sub(re.escape("[") + " *" + name + " *" + re.escape("]"), lambda _: have[key] or "подставьте сами", text, flags=re.IGNORECASE)
    return text


TARGET_KINDS = {"studio": "студия", "outstaff": "аутстафф", "agency": "агентство", "product": "продуктовая компания"}
PITCH_VARIANTS = {"staff": "штат или удалёнка", "contract": "контракт или аутстафф", "later": "оставить контакт на будущее"}


def target_markup(target_id: int, state: str = "new") -> dict:
    """Outreach card buttons (callback data t:<action>:<id>, handled by listener.py). After "sent" only the outcome buttons remain."""
    outcome = [{"text": "Ответили 💬", "callback_data": f"t:reply:{target_id}"}, {"text": "Неинтересно ❌", "callback_data": f"t:dead:{target_id}"}]
    if state == "sent":
        return {"inline_keyboard": [outcome]}
    first = [{"text": "Написал ✅", "callback_data": f"t:sent:{target_id}"}, {"text": "Позже ⏳", "callback_data": f"t:later:{target_id}"}]
    return {"inline_keyboard": [first, [outcome[1]]]}


def format_target(row, reminder: bool = False, returned: bool = False) -> str:
    """A hidden-market card as HTML (send with parse_mode="HTML"); the layout lives in cards.py."""
    return cards.target(row, TARGET_KINDS.get(row["kind"], row["kind"] or ""), PITCH_VARIANTS.get(row["pitch_variant"], row["pitch_variant"] or ""), reminder, returned)


def order_markup(order_id: int, url: str, state: str = "new") -> dict:
    """Freelance order card buttons (callback data f:<action>:<id>, handled by listener.py). After "sent" only the link stays."""
    link = [{"text": "Открыть заказ 🔗", "url": url}]
    if state == "sent":
        return {"inline_keyboard": [link]}
    return {"inline_keyboard": [
        link,
        [{"text": applied_label(False), "callback_data": f"f:sent:{order_id}"}, {"text": "Позже ⏳", "callback_data": f"f:later:{order_id}"}],
        [{"text": "Неинтересно ❌", "callback_data": f"f:dead:{order_id}"}],
    ]}


def format_order(row, returned: bool = False) -> str:
    """The card of a freelance order as HTML (send it with parse_mode="HTML"); the layout lives in freelance/card.py."""
    from .freelance import card
    return card.format_order(row, returned)


def format_vacancy(row) -> str:
    """A vacancy card as HTML (send with parse_mode="HTML"); the layout lives in cards.py."""
    if str(row["id"]).startswith("tg:"):
        return format_telegram_post(row)
    return cards.vacancy(row, STACK_WORD, STACK_LABELS.get(row["stack"], ""), FORMAT_NAMES, resume_checklist(row), ready_answers() if row["has_test"] else "")
