"""Handles the buttons under the bot's messages: ✕ deletes the message, ✅ marks the vacancy as applied.
A text reply to a vacancy card is treated as the employer's questions and answered from the profile.
Runs as a service: python -m jobbot.listener

Long polling through the same proxy as notify.py. Only presses from the configured chat are honoured.
If Telegram refuses to delete (messages older than 48 hours), the text is replaced by a short stub.
"""
import html
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone

import requests

from . import candidates, explain, getmatch, habr, hh, limits, llm, notify, redraw, settings, snoozed, stats, store, tgchannels, trudvsem
from .filters import CFG, SOURCE_NAMES, WORK_FORMATS, set_source, source_on
from .freelance import conf as freelance_conf, orders as freelance_orders
from .freelance import guard as freelance_guard
from .freelance.adapters import adapters as freelance_adapters
from .outreach import conf as outreach_conf, targets as outreach_targets
from .settings import ROOT
from .notify import API, DISMISS, applied_label, dismiss_markup, fill_contacts, ready_answers


def _call(method: str, payload: dict, timeout: int = 30) -> dict:
    proxy = settings.telegram_proxy()
    proxies = {"https": proxy, "http": proxy} if proxy else None
    url = API.format(token=settings.get("TELEGRAM_BOT_TOKEN"), method=method)
    return requests.post(url, json=payload, proxies=proxies, timeout=timeout).json()


def _handle(callback: dict, chat: str) -> None:
    message = callback.get("message") or {}
    chat_id = (message.get("chat") or {}).get("id")
    _call("answerCallbackQuery", {"callback_query_id": callback["id"]})
    data = callback.get("data") or ""
    if str(chat_id) != chat:
        return
    target = {"chat_id": chat_id, "message_id": message["message_id"]}
    if data.startswith("dismiss"):
        vacancy_id = data.partition(":")[2]
        if vacancy_id:
            store.mark_dismissed(store.connect(), vacancy_id)
        if not _call("deleteMessage", target).get("ok"):
            _call("editMessageText", {**target, "text": "❌ убрано"})
    elif data.startswith("later:"):
        vacancy_id = data.partition(":")[2]
        if vacancy_id:
            store.mark_later(store.connect(), vacancy_id, int(outreach_conf.cfg()["later_days"]))  # same period as the hidden market
        if not _call("deleteMessage", target).get("ok"):
            _call("editMessageText", {**target, "text": "⏳ отложено", "reply_markup": {"inline_keyboard": []}})
    elif data.startswith("applied:"):
        store.mark_applied(store.connect(), data[len("applied:"):])
        if not _call("deleteMessage", target).get("ok"):  # older than 48 hours: keep a short mark instead
            _call("editMessageText", {**target, "text": applied_label(True), "reply_markup": {"inline_keyboard": []}})
    elif data.startswith("t:"):
        _target_action(data, target)
    elif data.startswith("f:"):
        _order_action(data, target)
    elif data.startswith("fx:"):
        _freelance_switch(data[len("fx:"):], target)
    elif data == "rb:cancel":
        _rebuild_cancel(target)
    elif data in ("snz:yes", "snz:no"):
        _snoozed_answer(data == "snz:yes", target)
    elif data.startswith("ch:del:"):
        _channel_remove(data[len("ch:del:"):], target)
    elif data.startswith("hlp:"):
        for mid in data[len("hlp:"):].split(","):
            _call("deleteMessage", {"chat_id": chat_id, "message_id": int(mid)})
    elif data == "src:close":
        if not _call("deleteMessage", target).get("ok"):  # older than 48 hours: keep a mark, but no buttons
            _call("editMessageText", {**target, "text": "Источники: меню закрыто.", "reply_markup": {"inline_keyboard": []}})
    elif data.startswith("src:"):
        name = data[len("src:"):]
        if name in SOURCE_NAMES:
            set_source(name, not source_on(name))
        _call("editMessageReplyMarkup", {**target, "reply_markup": _switch_markup()})


def _snoozed_answer(yes: bool, target: dict) -> None:
    """Да or Нет on the question about snoozed cards of a switched-off section (jobbot/snoozed.py). Sending dozens of cards
    takes a minute, so it runs in a thread and the other buttons keep working meanwhile."""
    _call("editMessageText", {**target, "text": "Возвращаю отложенные карточки…" if yes else "Убираю отложенные карточки…", "reply_markup": {"inline_keyboard": []}})

    def work():
        try:
            result = snoozed.answer(store.connect(), yes)
        except Exception as e:  # noqa: BLE001 - the thread must not die silently
            result = f"Не получилось: {type(e).__name__}. Спрошу снова при следующей проверке."
        _call("editMessageText", {**target, "text": result})

    threading.Thread(target=work, daemon=True).start()


def _target_allows(status: str, action: str) -> bool:
    """Replied and not-interested are final. After "wrote" only the outcome buttons count: pressing "wrote" on an old card
    would schedule a second reminder, and "later" would take the target out of the wait for an answer."""
    if status in ("replied", "dead"):
        return False
    if status == "sent":
        return action in ("reply", "dead")
    return True


def _target_action(data: str, target: dict) -> None:
    """Buttons of an outreach card: t:sent|reply|later|dead:<target id>."""
    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return
    action, target_id = parts[1], int(parts[2])
    db = store.connect()
    row = outreach_targets.get(db, target_id)
    if not row:
        return
    if not _target_allows(row["status"], action):  # an old card or reminder still in the chat: the target has moved on
        _call("editMessageReplyMarkup", {**target, "reply_markup": {"inline_keyboard": []}})
        return
    if action == "sent":
        outreach_targets.mark_sent(db, target_id)
        if not _call("deleteMessage", target).get("ok"):  # older than 48 hours: keep the card with the outcome buttons
            _call("editMessageReplyMarkup", {**target, "reply_markup": notify.target_markup(target_id, "sent")})
    elif action == "reply":
        outreach_targets.set_status(db, target_id, "replied")
        _call("editMessageText", {**target, "text": f"💬 Ответили: {row['name']}", "reply_markup": {"inline_keyboard": []}})
    elif action in ("later", "dead"):
        if action == "later":
            outreach_targets.mark_later(db, target_id)
        else:
            outreach_targets.mark_dead(db, target_id)
        if not _call("deleteMessage", target).get("ok"):
            _call("editMessageText", {**target, "text": "⏳ отложено" if action == "later" else "❌ убрано", "reply_markup": {"inline_keyboard": []}})


def _order_action(data: str, target: dict) -> None:
    """Buttons of a freelance order card: f:sent|later|dead:<order id>."""
    parts = data.split(":")
    if len(parts) != 3 or not parts[2].isdigit():
        return
    action, order_id = parts[1], int(parts[2])
    db = store.connect()
    row = freelance_orders.get(db, order_id)
    if not row:
        return
    if row["status"] in ("sent", "dead"):  # an old copy of the card: the order has moved on
        _call("editMessageReplyMarkup", {**target, "reply_markup": notify.order_markup(order_id, row["url"], "sent")})
        return
    if action == "sent":
        freelance_orders.mark_sent(db, order_id)
        if not _call("deleteMessage", target).get("ok"):  # older than 48 hours: keep the card with the link
            _call("editMessageReplyMarkup", {**target, "reply_markup": notify.order_markup(order_id, row["url"], "sent")})
    elif action in ("later", "dead"):
        if action == "later":
            freelance_orders.mark_later(db, order_id, int(freelance_conf.cfg()["later_hours"]))
        else:
            freelance_orders.mark_dead(db, order_id)
        if not _call("deleteMessage", target).get("ok"):
            _call("editMessageText", {**target, "text": "⏳ отложено" if action == "later" else "❌ убрано", "reply_markup": {"inline_keyboard": []}})


def _vacancy_id(card: dict) -> str | None:
    """The id sits in the callback data of the card's ✅ button."""
    for row in (card.get("reply_markup") or {}).get("inline_keyboard", []):
        for button in row:
            data = button.get("callback_data") or ""
            if data.startswith("applied:"):
                return data[len("applied:"):]
    return None


def _reply(message: dict, text: str, parse_mode: str | None = None) -> None:
    payload = {"chat_id": message["chat"]["id"], "text": text[:4000],
               "disable_web_page_preview": True, "reply_markup": DISMISS}
    if not (message.get("text") or "").startswith("/"):  # a command message is removed once handled, so it is not quoted
        payload.update({"reply_to_message_id": message["message_id"], "allow_sending_without_reply": True})
    if parse_mode:
        payload["parse_mode"] = parse_mode
    _call("sendMessage", payload)


def _format_answers(items: list[tuple[str, str]], dashes=llm.plain_dashes, fill=fill_contacts) -> str:
    """Telegram HTML: the question in bold, the answer below it."""
    blocks = [f"<b>{html.escape(dashes(q))}</b>" + chr(10) + html.escape(dashes(fill(a))) for q, a in items if a]
    return (chr(10) * 2).join(blocks)


HELP_PATH = ROOT / "docs" / "bot-help.txt"


FORMAT_NAMES = {"REMOTE": "удалённо", "HYBRID": "гибрид", "ON_SITE": "офис"}


def _sources_text() -> str:
    """The "where the bot searches" list, built from the config and the source modules, so every copy shows its own."""
    queries = list(dict.fromkeys(q["text"] for q in CFG["search"]["queries"]))
    lines = []
    if source_on("hh"):
        lines.append(f"- hh.ru, при каждом запуске бота. Формат: {', '.join(FORMAT_NAMES.get(f, f) for f in WORK_FORMATS)}. "
                     f"Запросы: {', '.join(queries)}.")
    if source_on("habr") and habr.SIGNALS and CFG.get("habr_queries"):
        lines.append(f"- Habr Career, раз в {habr.CHECK_EVERY_SECONDS // 3600} ч.")
    if source_on("getmatch") and getmatch.SIGNALS:
        lines.append(f"- GetMatch, раз в {getmatch.CHECK_EVERY_SECONDS // 3600} ч.")
    if source_on("trudvsem") and CFG.get("trudvsem_queries"):
        regions = CFG.get("trudvsem_regions") or []
        where = f" Регионы: {', '.join(map(str, regions))}." if regions else " Вся Россия."
        lines.append(f"- Работа в России (trudvsem.ru), раз в {trudvsem.CHECK_EVERY_SECONDS // 3600} ч.{where}")
    watched = tgchannels.channels(store.connect())  # config.yaml plus the chat, minus the removed ones
    if source_on("telegram") and watched:
        lines.append(f"- Telegram-каналы, раз в {tgchannels.CHECK_EVERY_SECONDS // 3600} ч, посты не старше {tgchannels.MAX_AGE_DAYS} дней. "
                     "Только эти каналы (вместо письма бот готовит короткое личное сообщение автору поста):")
        lines += [f"  - @{c}" for c in watched]
    if lines:
        lines.append("Другие источники бот не смотрит.")
    elif all(not source_on(n) for n in SOURCE_NAMES):
        lines.append("Все источники отключены в config.yaml (sources).")
    else:
        lines.append("Включённые источники пока ничего не ищут: в config.yaml не заданы запросы или каналы.")
    return chr(10).join(lines)


def _parts(text: str, limit: int = 3800) -> list[str]:
    """Telegram refuses messages over 4096 characters: split by paragraphs, never inside one."""
    parts, cur = [], ""
    for para in text.split(chr(10) * 2):
        if cur and len(cur) + len(para) + 2 > limit:
            parts.append(cur)
            cur = para
        else:
            cur = f"{cur}{chr(10)}{chr(10)}{para}" if cur else para
    return parts + ([cur] if cur else [])


def _freelance_visible(db) -> bool:
    """The freelance section shows in the menu, /status, /limits and /help only in a copy that set it up (it is on, or has its
    profile file). Bot copies for other people never see it."""
    return freelance_conf.enabled(db) or freelance_conf.PROFILE_PATH.exists()


def _freelance_help() -> tuple[str, str]:
    """(the help block, the command lines) of the freelance section, or two empty strings when this copy does not use it."""
    path = ROOT / "docs" / "bot-help-freelance.txt"
    if not path.exists() or not _freelance_visible(store.connect()):
        return "", ""
    lines = [line for line in path.read_text(encoding="utf-8").splitlines(keepends=True) if not line.startswith("#")]
    block, _, commands = "".join(lines).partition("=====" + chr(10))
    return block.strip(chr(10)) + chr(10) * 2, commands.strip(chr(10)) + chr(10)


def _send_help(chat) -> None:
    text = HELP_PATH.read_text(encoding="utf-8").replace("{sources}", _sources_text()) if HELP_PATH.exists() else "Инструкции пока нет."
    block, commands = _freelance_help()
    text = text.replace("{freelance}" + chr(10) * 2, block).replace("{freelance_commands}" + chr(10), commands)
    ids = []
    for part in _parts(text):
        ids.append(_call("sendMessage", {"chat_id": chat, "text": part, "disable_web_page_preview": True})["result"]["message_id"])
    # only the last part carries the hide button; it removes every part of this help at once
    markup = {"inline_keyboard": [[{"text": "Скрыть справку ❌", "callback_data": "hlp:" + ",".join(map(str, ids))}]]}
    _call("editMessageReplyMarkup", {"chat_id": chat, "message_id": ids[-1], "reply_markup": markup})


def _delete_message(message: dict) -> None:
    """Commands are not kept in the chat: once handled, the bot removes the user's message (allowed for private chats, within 48 hours)."""
    _call("deleteMessage", {"chat_id": message["chat"]["id"], "message_id": message["message_id"]})


def _handle_message(message: dict, chat: str) -> None:
    """Answer /help and /start, the owner's question about a card («бот ...»), or employer and client questions pasted as a reply."""
    words = (message.get("text") or "").split()
    command = words[0].split("@")[0] if words else ""
    if str(message["chat"]["id"]) == chat and command in ("/help", "/start", "/stop", "/stats", "/stats_month", "/stats_year", "/stats_all", "/rebuild", "/redraw", "/restore", "/restore_later", "/channels", "/addchannel", "/switch", "/status", "/search_status", *LIMIT_COMMANDS, "/hidden_on", "/hidden_off", *HIDDEN_COMMANDS, *FREELANCE_COMMANDS, *stats.KINDS):
        _command(message, command, chat, words[1:])
        return _delete_message(message)
    card, question = message.get("reply_to_message"), (message.get("text") or "").strip()
    if str(message["chat"]["id"]) != chat or not card or not question or not (card.get("from") or {}).get("is_bot"):
        return
    db = store.connect()
    if store.spend_last_day(db) >= limits.budget_usd(db):
        return _reply(message, "Суточный лимит расходов на ИИ исчерпан, ответ будет позже.")
    own = explain.owner_question(question)
    try:
        if own is not None:
            return _explain(db, message, card, own)
        table, row = explain.card_row(db, card.get("message_id"))
        if table == "orders":
            return _answer_client(db, message, card, row, question)
        profile = candidates.load_profile()
        if not profile:
            return _reply(message, "Нет файла профиля, ответить не могу.")
        vacancy_id = _vacancy_id(card) or (row["id"] if table == "vacancies" else "")
        description = hh.load_cache().get(vacancy_id, "")
        ready = ready_answers(mask=True)  # the model never sees the real phone number
        items, usage = llm.answer_questions(profile, card.get("text") or "", description, ready, question)
        store.log_usage(db, *usage)
    except RuntimeError:
        return _reply(message, "Модель не ответила, попробуйте ещё раз.")
    text = _format_answers(items)
    if text:
        _reply(message, text, "HTML")
    else:
        _reply(message, "Не получилось составить ответ.")


def _explain(db, message: dict, card: dict, question: str) -> None:
    """The owner asks the bot about its own text."""
    if not question:
        return _reply(message, "Напишите вопрос после слова «бот», например: бот, почему тут такой стек?")
    profile, materials, rules = explain.context(db, card)
    if not profile:
        return _reply(message, "Нет файла профиля, ответить не могу.")
    answer, usage = llm.explain(profile, materials, rules, question)
    store.log_usage(db, *usage)
    _reply(message, answer or "Не получилось составить ответ.")


def _answer_client(db, message: dict, card: dict, row, question: str) -> None:
    """A customer's questions on an order card: the freelance profile, no contacts, medium dash."""
    profile = freelance_conf.load_profile()
    if not profile:
        return _reply(message, "Нет файла фриланс-профиля, ответить не могу.")
    order = llm._order_text(dict(row))
    items, usage = llm.answer_client(profile, order, card.get("text") or "", question)
    store.log_usage(db, *usage)
    text = _format_answers(items, llm.medium_dashes, fill=str)  # exchanges forbid contacts: nothing is filled in
    if not text:
        return _reply(message, "Не получилось составить ответ.")
    answers = " ".join(a for _, a in items)
    problems = freelance_guard.bid_problems(answers, f"{row['title']} {row['text']}")
    if freelance_guard.blanks(answers):
        problems.append("есть места в [квадратных скобках], впишите сами")
    for problem in problems:
        text += chr(10) * 2 + "⚠️ " + html.escape(problem) + ": уберите это перед отправкой" * (not problem.startswith("есть места"))
    _reply(message, text, "HTML")


def _report_failure(update: dict, chat: str) -> None:
    """Tell the user that their message was not handled, without the exception text (it may hold the token URL)."""
    message = update.get("message")
    if not message or str(message["chat"]["id"]) != chat:
        return
    try:
        _reply(message, "Не получилось обработать сообщение, попробуйте ещё раз.")
    except Exception:  # noqa: BLE001 - the reply itself failed; nothing more to do
        pass


def _command(message: dict, command: str, chat: str, args: list[str] | None = None) -> None:
    """Chat commands: help and start/stop of the search, the monthly figures and the hand-reported outcomes."""
    db = store.connect()
    if command in ("/help", "/start"):
        was_paused = store.get_meta(db, "paused", "0") == "1"
        if command == "/start":
            store.set_meta(db, "paused", "0")
        _send_help(chat)
        if command == "/start" and was_paused:
            _reply(message, "Поиск возобновлён.")
    elif command == "/stop":
        store.set_meta(db, "paused", "1")
        _reply(message, "Поиск остановлен: новые вакансии не ищутся и не присылаются. Команды работают. /start возобновит поиск.")
    elif command in ("/stats", "/stats_month"):
        now = datetime.now(timezone.utc)
        _reply(message, stats.month(db, now.year, now.month))
    elif command == "/stats_year":
        _reply(message, stats.year_to_date(db, datetime.now(timezone.utc).year))
    elif command == "/stats_all":
        _reply(message, stats.all_time(db))
    elif command == "/rebuild":
        _start_rebuild(message, args or [])
    elif command == "/redraw":
        progress = _call("sendMessage", {"chat_id": message["chat"]["id"], "text": "Перерисовываю карточки в чате, это займёт около минуты.", "reply_markup": DISMISS})
        done = redraw.redraw_all(db)
        if progress.get("ok"):  # the "working" message goes away when the work is over; the result below stays
            _call("deleteMessage", {"chat_id": message["chat"]["id"], "message_id": progress["result"]["message_id"]})
        _reply(message, "Готово: " + (", ".join(f"{k} {v}" for k, v in done.items()) if done else "карточек для перерисовки нет") + ".")
    elif command == "/restore":
        _restore(message, args or [])
    elif command == "/restore_later":
        _restore_later(message)
    elif command == "/channels":
        _show_channels(db, chat)
    elif command == "/addchannel":
        _reply(message, tgchannels.add_channel(db, " ".join(args or [])))
    elif command == "/switch":
        _send_switch(chat)
    elif command in ("/status", "/search_status"):
        _reply(message, _status_text(db))
    elif command in LIMIT_COMMANDS:
        _reply(message, _limit_command(db, command, args or []))
    elif command in ("/hidden", "/hidden_on", "/hidden_off"):
        if command != "/hidden":
            outreach_conf.set_enabled(db, command == "/hidden_on")
        elif args and args[0].lower() in ("on", "off"):  # the old form keeps working
            outreach_conf.set_enabled(db, args[0].lower() == "on")
        _show_hidden(db, chat)
    elif command in HIDDEN_COMMANDS:
        _reply(message, _hidden_command(db, command, args or []))
    elif command in FREELANCE_COMMANDS:
        if command != "/freelance":
            freelance_conf.set_enabled(db, command == "/freelance_on")
        _show_freelance(db, chat)
    else:  # an outcome: /interview or /offer
        stats.add(db, stats.KINDS[command], int(time.time()))
        _reply(message, f"Записал: {stats.KINDS[command]}.")


HIDDEN_COMMANDS = ("/hidden", "/targets", "/followups", "/addtarget", "/setcontact", "/sources", "/removesource")
FREELANCE_COMMANDS = ("/freelance", "/freelance_on", "/freelance_off")
STATUS_RU = {"new": "найдено, сообщение не готово", "drafted": "сообщение готово", "notified": "карточка отправлена", "sent": "вы написали",
             "replied": "ответили", "later": "отложено", "dead": "не интересно"}


def _hidden_command(db, command: str, args: list[str]) -> str:
    """The outreach commands. Answers with a short text for the chat."""
    if command == "/hidden":
        sub = args[0].lower() if args else "status"
        if sub in ("on", "off"):
            outreach_conf.set_enabled(db, sub == "on")
            return ("Скрытый рынок включён: бот ищет студии и компании сам и присылает карточки с готовым сообщением." if sub == "on"
                    else "Скрытый рынок выключен: поиск, расходы и карточки остановлены. /hidden_on включит снова.")
        if outreach_conf.enabled(db):
            return "Скрытый рынок" + chr(10) + "Статус: ✅ включён" + chr(10) + chr(10) + "Бот ищет компании сам и присылает карточки с готовым сообщением." + chr(10) + chr(10) + "Выключить: /hidden_off"
        return "Скрытый рынок" + chr(10) + "Статус: ⛔ выключен" + chr(10) + chr(10) + "Поиск компаний и расходы остановлены." + chr(10) + chr(10) + "Включить: /hidden_on"
    if command == "/targets":
        funnel = outreach_targets.funnel(db)
        if not funnel:
            return "Целей пока нет."
        return "Скрытый рынок, воронка:" + chr(10) + chr(10).join(f"- {STATUS_RU.get(s, s)}: {n}" for s, n in funnel.items())
    if command == "/followups":
        rows = db.execute("SELECT id, name, follow_up_at FROM targets WHERE status='sent' ORDER BY follow_up_at").fetchall()
        if not rows:
            return "Ждущих ответа нет."
        return "Ждём ответа:" + chr(10) + chr(10).join(
            f"- {r['name']}: напомню {datetime.fromtimestamp(r['follow_up_at'], timezone.utc):%d.%m}" for r in rows)
    if command == "/addtarget":
        url = args[0] if args else ""
        if not url.startswith(("http://", "https://")):
            return "Напишите адрес сайта: /addtarget https://studio.example"
        if not outreach_targets.queue(db, url, "manual"):
            return "Этот адрес уже есть в очереди или проверен."
        return "Добавил в очередь, разберу при следующем проходе."
    if command == "/setcontact":
        if len(args) < 2 or not args[0].isdigit():
            return "Формат: /setcontact 12 @username, /setcontact 12 почта@сайт.ру или /setcontact 12 wa.me/79001234567 (номер цели в карточке)."
        value = " ".join(args[1:])
        channel = ("telegram" if value.startswith("@") or "t.me/" in value else "whatsapp" if "wa.me/" in value or "whatsapp" in value.lower()
                   else "email" if "@" in value else "other")
        if not outreach_targets.get(db, int(args[0])):
            return "Такой цели нет."
        outreach_targets.set_contact(db, int(args[0]), channel, value)
        return "Контакт записан."
    if command == "/sources":
        rows = outreach_targets.active_sources(db)
        if not rows:
            return "Найденных ботом источников пока нет."
        return "Источники, которые бот нашёл сам (убрать: /removesource номер):" + chr(10) + chr(10).join(
            f"{r['rid']}. {r['name']} ({'канал' if r['kind'] == 'channel' else 'каталог или статья'}) {r['url']}" for r in rows)
    # /removesource
    if not args or not args[0].isdigit():
        return "Формат: /removesource 5 (номер из /sources)."
    row = outreach_targets.remove_source_by_rowid(db, int(args[0]))
    if not row:
        return "Такого источника нет."
    if row["kind"] == "channel":
        tgchannels.forget_channel(db, row["name"])
    return f"Убрал: {row['name']}. Он больше не появится."


def _restore(message: dict, args: list[str]) -> None:
    """/restore N: send back the last N cards the user removed with ✅ or ❌, from all sections together: vacancies,
    hidden-market targets, freelance orders (N defaults to 1, at most 20). The ✅ is undone too: the card is open again."""
    try:
        count = int(args[0]) if args else 1
    except ValueError:
        return _reply(message, "Напишите число: /restore 3 вернёт три последние убранные карточки.")
    if not 1 <= count <= 20:
        return _reply(message, "Можно вернуть от 1 до 20 карточек.")
    db = store.connect()
    found = [(r["gone_at"] or 0, "v", r) for r in db.execute(
        "SELECT *, CASE WHEN status='dismissed' THEN dismissed_at ELSE applied_at END AS gone_at FROM vacancies "
        "WHERE status='dismissed' OR (status='notified' AND applied_at IS NOT NULL) ORDER BY gone_at DESC LIMIT ?", (count,))]
    found += [(r["gone_at"], "t", r) for r in outreach_targets.removed(db, count)]
    found += [(r["gone_at"], "o", r) for r in freelance_orders.removed(db, count)]
    found.sort(key=lambda item: item[0], reverse=True)
    if not found:
        return _reply(message, "Нечего возвращать: убранных карточек нет.")
    done = 0
    for _, kind, row in found[:count]:
        if kind == "v":
            db.execute("UPDATE vacancies SET status='notified', dismissed_at=NULL, applied_at=NULL WHERE id=?", (row["id"],))
            db.commit()
            fresh = db.execute("SELECT * FROM vacancies WHERE id=?", (row["id"],)).fetchone()
            message_id = notify.send_card("↩️ <i>Возвращено: карточка снова в работе</i>\n\n" + notify.format_vacancy(fresh), row["id"], parse_mode="HTML")
            if message_id is not None:
                store.mark_notified(db, row["id"], message_id)
        elif kind == "t":
            message_id = notify.send_card(notify.format_target(row, returned=True), markup=notify.target_markup(row["id"]), parse_mode="HTML")
            if message_id is not None:
                outreach_targets.mark_restored(db, row["id"], message_id)
        else:
            message_id = notify.send_card(notify.format_order(row, returned=True), markup=notify.order_markup(row["id"], row["url"]), parse_mode="HTML")
            if message_id is not None:
                freelance_orders.mark_restored(db, row["id"], message_id)
        if message_id is not None:
            done += 1
            time.sleep(0.3)
    if done < len(found[:count]):
        _reply(message, f"Вернул {done} из {len(found[:count])}: остальные Telegram не принял, повторите /restore позже.")


_restoring_later = threading.Lock()  # a double tap would send every card twice


def _restore_later(message: dict) -> None:
    """/restore_later: all snoozed ("Позже") cards at once. In a thread, like the Да button: dozens of cards take a minute."""
    if not _restoring_later.acquire(blocking=False):
        return _reply(message, "Уже возвращаю отложенные карточки.")

    def work():
        try:
            done, total = snoozed.restore_all(store.connect())
            if not total:
                _reply(message, "Отложенных карточек нет.")
            elif done < total:
                _reply(message, f"Вернул {done} из {total}. Если что-то осталось отложенным, повторите /restore_later позже.")
            else:
                _reply(message, f"Вернул отложенных карточек: {done}.")
        except Exception as e:  # noqa: BLE001 - the thread must not die silently; no error text, it may hold the token URL
            _reply(message, f"Не получилось вернуть все карточки: {type(e).__name__}. Повторите /restore_later позже.")
        finally:
            _restoring_later.release()

    threading.Thread(target=work, daemon=True).start()


def _rebuild_running() -> bool:
    """True while another rebuild holds the lock (tools/rebuild_drafts.py takes it for the whole run)."""
    try:
        import fcntl
        with open(ROOT / "data" / "rebuild.lock", "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return False
    except BlockingIOError:
        return True
    except (ImportError, OSError):
        return False


def _start_rebuild(message: dict, args: list[str]) -> None:
    """/rebuild: write the drafts again for vacancies without ✅ or ✕ (tools/rebuild_drafts.py), in a separate process.

    /rebuild rebuilds everything open: vacancies, hidden-market targets, freelance orders; /rebuild 7 the 7 newest of all of them together.
    The listener only starts it and answers; the rebuild reports its result to the chat itself. A /rebuild while another
    rebuild runs is never refused: the old run is asked to stop after the card it is writing, and the new one waits for it
    and starts at once (two runs never work together). Only a repeat within 20 seconds is ignored, as a double tap.
    """
    count = None
    if args:
        if not (args[0].isdigit() and 0 < int(args[0]) <= 500):
            return _reply(message, "Напишите /rebuild, чтобы пересобрать всё открытое, или /rebuild 7, чтобы только 7 последних (вакансии, скрытый рынок и заказы вместе).")
        count = int(args[0])
    db = store.connect()
    last = int(store.get_meta(db, "rebuild_started", "0"))
    if time.time() - last < 20:
        return _reply(message, "Пересборка только что запущена, повторно нажимать не нужно.")
    running = _rebuild_running()
    replace = ROOT / "data" / "rebuild.replace"
    previous = replace.read_text().strip() if replace.exists() else ""
    started = max(int(time.time()), int(previous) + 1 if previous.isdigit() else 0)  # strictly newer than any run before
    # every run started earlier than this one (running or still waiting for the lock) stops after its current card
    replace.write_text(str(started))
    open_now = db.execute("SELECT COUNT(*) FROM vacancies WHERE letter IS NOT NULL AND letter <> '' AND applied_at IS NULL AND status IN ('ready', 'notified')").fetchone()[0]
    store.set_meta(db, "rebuild_started", str(started))
    targets_now = db.execute("SELECT COUNT(*) FROM targets WHERE status IN ('drafted', 'notified') AND (pitch <> '' OR mail_pitch <> '')").fetchone()[0]
    orders_now = db.execute("SELECT COUNT(*) FROM orders WHERE status IN ('notified', 'later') AND (expires IS NULL OR expires = 0 OR expires >= ?)", (int(time.time()),)).fetchone()[0] if freelance_conf.enabled(db) else 0
    parts = [f"вакансий {open_now}", f"скрытый рынок {targets_now}"] + ([f"заказов {orders_now}"] if freelance_conf.enabled(db) else [])
    total = open_now + targets_now + orders_now
    if count:
        text = f"Пересборка запущена: {min(count, total)} последних из {total} открытых (" + ", ".join(parts) + ")."
    else:
        text = "Пересборка запущена для всего открытого (" + ", ".join(parts) + "). Это долго: десятки минут. Только последние: /rebuild 7."
    if running:
        text = "Прошлую пересборку останавливаю после карточки, которую она пишет сейчас. " + text
    # the cancel button; the rebuild removes it when it ends (the message id goes to the process as --msg)
    sent = _call("sendMessage", {"chat_id": message["chat"]["id"], "text": text,
                                 "reply_markup": {"inline_keyboard": [[{"text": "Отменить пересборку ❌", "callback_data": "rb:cancel"}]]}})
    message_id = str(sent["result"]["message_id"]) if sent.get("ok") else ""
    command = [sys.executable, "-m", "tools.rebuild_drafts", "--wait", "--started", str(started), "--msg", message_id] + (["--last", str(count)] if count else [])
    with open(ROOT / "data" / "rebuild.log", "a", encoding="utf-8") as log:
        log.write(f"--- {datetime.now().isoformat(timespec='seconds')} {' '.join(command[2:])}\n")
        subprocess.Popen(command, cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT)


def _rebuild_cancel(target: dict) -> None:
    """The cancel button of a rebuild: leaves a flag file; the rebuild stops after the card it is writing and reports what it did."""
    if _rebuild_running():
        (ROOT / "data" / "rebuild.cancel").write_text(str(target["message_id"]))  # only the run started by this message stops
        text = "Отмена принята: пересборка остановится после карточки, которую пишет сейчас. Итог придёт сообщением."
    else:
        text = "Пересборка уже не идёт."
    _call("editMessageText", {**target, "text": text, "reply_markup": {"inline_keyboard": []}})


LIMIT_COMMANDS = ("/limits", "/limit_cards", "/limit_hidden", "/limit_queue", "/limit_orders", "/limit_budget")
LIMIT_NAMES = {"/limit_cards": "cards", "/limit_hidden": "hidden", "/limit_queue": "queue", "/limit_orders": "orders", "/limit_budget": "budget"}


def _limits_text(db) -> str:
    cards = limits.cards_per_day(db)
    return chr(10).join([
        "Лимиты (скользящие 24 часа)",
        "",
        "📋 Вакансии: " + (f"{cards} карточек в сутки" if cards else "без лимита"),
        "↳ изменить: /limit_cards 12",
        "↳ выключить: /limit_cards off",
        "",
        f"🎯 Скрытый рынок: {limits.hidden_per_day(db)} новых карточек в сутки",
        "↳ изменить: /limit_hidden 25",
        "",
        f"📥 Очередь скрытого рынка: до {limits.queue_max(db)} компаний",
        "↳ когда она полная, поиск новых компаний ждёт",
        "↳ изменить: /limit_queue 100",
        "",
        *([f"🛒 Заказы на биржах: {limits.orders_per_day(db)} карточек в сутки", "↳ изменить: /limit_orders 20", ""] if _freelance_visible(db) else []),
        f"💲 Расход на ИИ: ${limits.budget_usd(db):g} в сутки",
        "↳ изменить: /limit_budget 1.5",
    ])


def _limit_command(db, command: str, args: list[str]) -> str:
    if command == "/limits":
        return _limits_text(db)
    if not args:
        return "Напишите значение, например " + command + (" off" if command == "/limit_cards" else " 10") + ". Текущие лимиты: /limits."
    error = limits.set_limit(db, LIMIT_NAMES[command], args[0])
    return error + " Пример: " + command + " 10" if error else "Готово." + chr(10) + _limits_text(db)


def _status_text(db) -> str:
    """/status: what is running now, the regular vacancy search and the hidden market, and the sources of each."""
    from .outreach import search as outreach_search
    nl = chr(10)
    paused = store.get_meta(db, "paused", "0") == "1"
    mark = lambda on: "✅" if on else "⛔"
    lines = ["⏸ Поиск остановлен: " + "ничего не ищется и не присылается. /start запустит." if paused else "▶️ Поиск запущен.", ""]
    lines.append("📋 Вакансии: " + ("остановлено" if paused else "работает"))
    for name in SOURCE_NAMES:
        extra = f" ({len(tgchannels.channels(db))} каналов)" if name == "telegram" else ""
        lines.append(f"  {mark(source_on(name))} {SWITCH_LABELS[name]}{extra}")
    lines.append("  Включить или выключить источники: /switch")
    lines.append("")
    on = outreach_conf.enabled(db)
    state = "выключен" if not on else "включён, но поиск остановлен" if paused else "работает"
    lines.append("🎯 Скрытый рынок: " + state)
    if on:
        cfg = outreach_conf.cfg()
        engines = [f"{mark(outreach_search._has_credentials(p))} {p}" for p in cfg["discovery"]["providers"]]
        found = outreach_targets.active_sources(db)
        funnel = outreach_targets.funnel(db)
        lines.append("  Поисковые системы: " + (", ".join(engines) or "не заданы"))
        lines.append(f"  Найденных источников: {len(found)} (/sources)")
        waiting = funnel.get("new", 0) + funnel.get("drafted", 0)
        lines.append(f"  Ждут своей очереди: {waiting} из {limits.queue_max(db)}, до {limits.hidden_per_day(db)} карточек в сутки")
        if waiting >= limits.queue_max(db):
            lines.append("  Очередь полная: новые компании не ищутся, пока она не уменьшится.")
    lines.append("  Включить: /hidden_on, выключить: /hidden_off")
    if _freelance_visible(db):
        lines.append("")
        on = freelance_conf.enabled(db)
        lines.append("🛒 Заказы на биржах: " + ("выключено" if not on else "включено, но поиск остановлен" if paused else "работает"))
        if on:
            for name, adapter in freelance_adapters().items():
                lines.append(f"  {mark(freelance_conf.exchange_on(db, name))} {adapter.LABEL}")
            funnel = freelance_orders.funnel(db)
            lines.append(f"  Карточек за сутки: {freelance_orders.cards_last_day(db)} из {limits.orders_per_day(db)}, ждут своей очереди: {funnel.get('drafted', 0)}")
        lines.append("  Меню: /freelance, включить: /freelance_on, выключить: /freelance_off")
    return nl.join(lines)


def _hidden_text(db) -> str:
    """The one window of /hidden: the state and the command that changes it."""
    if outreach_conf.enabled(db):
        return ("Скрытый рынок" + chr(10) + "Статус: Включён ✅" + chr(10) + chr(10)
                + "Бот ищет компании сам и присылает карточки с готовым сообщением." + chr(10) + chr(10)
                + "Выключить: /hidden_off")
    return ("Скрытый рынок" + chr(10) + "Статус: Выключен ❌" + chr(10) + chr(10)
            + "Поиск компаний и расходы остановлены." + chr(10) + chr(10)
            + "Включить: /hidden_on")


def _show_hidden(db, chat: str) -> None:
    """Replaces the previous /hidden window with a new one, so only the current state stays in the chat."""
    old = store.get_meta(db, "hidden_window", "")
    if old:
        _call("deleteMessage", {"chat_id": chat, "message_id": int(old)})
    close = {"inline_keyboard": [[{"text": "Скрыть меню ❌", "callback_data": "src:close"}]]}
    sent = _call("sendMessage", {"chat_id": chat, "text": _hidden_text(db), "reply_markup": close})
    if sent.get("ok"):
        store.set_meta(db, "hidden_window", str(sent["result"]["message_id"]))


def _freelance_text(db) -> str:
    """The window of /freelance: whether the section works and what the buttons below switch."""
    nl = chr(10)
    if freelance_conf.enabled(db):
        head = "Заказы на биржах" + nl + "Статус: Включено ✅" + nl + nl + "Бот следит за новыми заказами, отбирает подходящие и присылает карточку с готовым предложением. Отправляете вы."
    else:
        head = "Заказы на биржах" + nl + "Статус: Выключено ❌" + nl + nl + "Заказы не читаются, расходов на ИИ нет."
    return head + nl + nl + "Кнопки ниже включают и выключают сам раздел и каждую биржу. Лимит карточек: /limit_orders."


def _freelance_markup(db) -> dict:
    on = freelance_conf.enabled(db)
    rows = [[{"text": f"Раздел: {'включён ✅' if on else 'выключен ⛔'}", "callback_data": "fx:_all"}]]
    rows += [[{"text": f"{a.LABEL} {'✅' if freelance_conf.exchange_on(db, n) else '⛔'}", "callback_data": f"fx:{n}"}] for n, a in freelance_adapters().items()]
    return {"inline_keyboard": rows + [[{"text": "Скрыть меню ❌", "callback_data": "src:close"}]]}


def _freelance_switch(name: str, target: dict) -> None:
    """A button of the /freelance window: the whole section (fx:_all) or one exchange (fx:<name>) flips."""
    db = store.connect()
    if name == "_all":
        freelance_conf.set_enabled(db, not freelance_conf.enabled(db))
    elif name in freelance_adapters():
        freelance_conf.set_exchange(db, name, not freelance_conf.exchange_on(db, name))
    _call("editMessageText", {**target, "text": _freelance_text(db), "reply_markup": _freelance_markup(db)})


def _show_freelance(db, chat: str) -> None:
    """Replaces the previous /freelance window with a new one, so only the current state stays in the chat."""
    old = store.get_meta(db, "freelance_window", "")
    if old:
        _call("deleteMessage", {"chat_id": chat, "message_id": int(old)})
    sent = _call("sendMessage", {"chat_id": chat, "text": _freelance_text(db), "reply_markup": _freelance_markup(db)})
    if sent.get("ok"):
        store.set_meta(db, "freelance_window", str(sent["result"]["message_id"]))


def _channels_text(db) -> str:
    """The window of /channels: which public Telegram channels the bot reads for vacancies."""
    nl = chr(10)
    names = tgchannels.channels(db)
    if not names:
        return "📡 Telegram-каналы" + nl + nl + "Каналов нет, бот ничего не читает. Добавить: /addchannel имя."
    return (f"📡 Telegram-каналы: {len(names)}" + nl + nl + "Бот читает их раз в несколько часов и присылает подходящие посты. "
            "Нажмите на канал, чтобы убрать его: он не вернётся сам. Вернуть: /addchannel имя. Включить или выключить все сразу: /switch.")


def _channels_markup(db) -> dict:
    """One 🗑 button per channel (two to a row), then the close button. callback_data ch:del:<name>, at most 39 bytes."""
    buttons = [{"text": f"🗑 @{c}", "callback_data": f"ch:del:{c}"} for c in tgchannels.channels(db)]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    return {"inline_keyboard": rows + [[{"text": "Скрыть меню ❌", "callback_data": "src:close"}]]}


def _channel_remove(name: str, target: dict) -> None:
    """A 🗑 button of the /channels window: the channel is removed (also one from config.yaml) and the window redraws."""
    db = store.connect()
    tgchannels.forget_channel(db, name)
    _call("editMessageText", {**target, "text": _channels_text(db), "reply_markup": _channels_markup(db)})


def _show_channels(db, chat: str) -> None:
    """Replaces the previous /channels window with a new one, so only the current list stays in the chat."""
    old = store.get_meta(db, "channels_window", "")
    if old:
        _call("deleteMessage", {"chat_id": chat, "message_id": int(old)})
    sent = _call("sendMessage", {"chat_id": chat, "text": _channels_text(db), "reply_markup": _channels_markup(db)})
    if sent.get("ok"):
        store.set_meta(db, "channels_window", str(sent["result"]["message_id"]))


SWITCH_LABELS = {"hh": "hh.ru", "habr": "Habr Career", "getmatch": "GetMatch", "trudvsem": "Работа в России", "telegram": "Telegram-каналы"}


def _switch_markup() -> dict:
    """One button per job source: ✅ on, ⛔ off. Pressing one flips it."""
    rows = [[{"text": f"{SWITCH_LABELS[n]} {'✅' if source_on(n) else '⛔'}", "callback_data": f"src:{n}"}] for n in SOURCE_NAMES]
    return {"inline_keyboard": rows + [[{"text": "Скрыть меню ❌", "callback_data": "src:close"}]]}


def _send_switch(chat: str) -> None:
    _call("sendMessage", {"chat_id": chat, "text": "Источники поиска. Нажмите, чтобы включить или выключить. Действует со следующего прохода. "
                          "Скрытый рынок (/hidden) и список каналов (/channels) здесь не переключаются." + chr(10) + ("Скрытый рынок: Включён ✅." if outreach_conf.enabled(store.connect()) else "Скрытый рынок: Выключен ❌.") + " Меню скрытого рынка: /hidden.", "reply_markup": _switch_markup()})


MENU = [
    ("start", "Как пользоваться и запустить поиск"),
    ("stop", "Остановить поиск"),
    ("status", "Что сейчас запущено и какие источники"),
    ("limits", "Лимиты карточек и расхода на ИИ"),
    ("limit_cards", "Лимит карточек вакансий в сутки: /limit_cards 12"),
    ("limit_hidden", "Лимит карточек скрытого рынка: /limit_hidden 25"),
    ("limit_queue", "Максимум целей в очереди скрытого рынка: /limit_queue 100"),
    ("limit_budget", "Лимит расхода на ИИ в долларах: /limit_budget 1.5"),
    ("stats_month", "Статистика за текущий месяц"),
    ("stats_year", "Статистика за год"),
    ("stats_all", "Статистика за всё время"),
    ("interview", "Записать собеседование"),
    ("offer", "Записать оффер"),
    ("rebuild", "Заново написать тексты для всего открытого"),
    ("redraw", "Перерисовать карточки в новом оформлении"),
    ("restore", "Вернуть последние убранные карточки: /restore 3"),
    ("restore_later", "Вернуть сейчас все отложенные карточки"),
    ("channels", "Каналы, которые проверяет бот (убрать кнопкой)"),
    ("switch", "Включить или выключить источники поиска"),
    ("addchannel", "Добавить канал: /addchannel имя"),
    ("hidden", "Скрытый рынок: состояние"),
    ("hidden_on", "Скрытый рынок: включить"),
    ("hidden_off", "Скрытый рынок: выключить"),
    ("targets", "Скрытый рынок: воронка"),
    ("followups", "Скрытый рынок: ждём ответа"),
    ("addtarget", "Скрытый рынок: добавить сайт: /addtarget адрес"),
    ("setcontact", "Скрытый рынок: контакт: /setcontact номер @имя"),
    ("sources", "Скрытый рынок: найденные источники"),
    ("removesource", "Скрытый рынок: убрать источник: /removesource номер"),
    ("help", "Инструкция"),
]
FREELANCE_MENU = [  # added to the menu only in a copy that uses the section (see _freelance_visible)
    ("freelance", "Заказы на биржах: меню"),
    ("freelance_on", "Заказы на биржах: включить"),
    ("freelance_off", "Заказы на биржах: выключить"),
    ("limit_orders", "Лимит карточек заказов в сутки: /limit_orders 20"),
]


def _announce(chat: str) -> None:
    """On the first start of a bot copy: register the command menu and send the instruction once."""
    db = store.connect()
    menu = [*MENU[:-1], *(FREELANCE_MENU if _freelance_visible(db) else []), MENU[-1]]  # /help stays last
    _call("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in menu]})
    if store.get_meta(db, "help_sent", "0") != "1":
        _send_help(chat)
        store.set_meta(db, "help_sent", "1")


def run() -> None:
    chat = settings.get("TELEGRAM_CHAT_ID")
    try:
        _announce(chat)
    except (requests.RequestException, ValueError, KeyError):  # Telegram may be unreachable at start; /help still works later
        pass
    offset = 0
    failures = 0
    while True:
        try:
            data = _call("getUpdates", {"offset": offset, "timeout": 50, "allowed_updates": ["callback_query", "message"]}, timeout=70)
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                try:
                    if "callback_query" in update:
                        _handle(update["callback_query"], chat)
                    elif "message" in update:
                        _handle_message(update["message"], chat)
                except Exception:  # noqa: BLE001 - one bad update must not stop the others; never print (the URL holds the token)
                    _report_failure(update, chat)
            failures = 0
        except (requests.RequestException, ValueError, KeyError):  # never print the error: the URL holds the token
            failures += 1
            time.sleep(min(5 * failures, 60))


if __name__ == "__main__":
    run()
