"""Telegram cards of vacancies, channel posts and hidden-market targets, as HTML: emoji per section, bold headings, and every text
the person edits and sends (a letter, a message, a mail) in a <pre> block that copies with one tap. Pure formatting: no config, no
network, so tests can import it. Everything that came from outside is escaped. Send these with parse_mode="HTML".
The freelance order card has its own module (freelance/card.py) with the same conventions."""
from html import escape

from .text import clip, tidy_paragraphs

POST_SHOWN = 800       # characters of a channel post shown in its card
POST_OLD_CAP = 500     # older posts were saved cut at exactly this length, in the middle of a word

COPY_HINT = "<i>(нажмите на текст, чтобы скопировать)</i>"
FITS = {"yes": "🟢 Подходит", "maybe": "🟡 Возможно"}


def e(value) -> str:
    return escape(str(value if value is not None else ""), quote=False)


def pre(text) -> str:
    return f"<pre>{e(text)}</pre>"


def letter_pre(text) -> str:
    """A letter or message in the one layout (greeting on its own line, one blank line between paragraphs), also an old saved one."""
    return pre(tidy_paragraphs(text))


def _post_text(snippet) -> str:
    """The post text for the card: cut at a word with "…" (a post saved with the old 500-character cut gets the same treatment)."""
    snippet = snippet or ""
    return clip(snippet, POST_OLD_CAP - 1 if len(snippet) == POST_OLD_CAP else POST_SHOWN)


def _fit(row, extra: str = "") -> str:
    return FITS.get(row["fit"], f"❔ {e(row['fit'])}") + extra


def _warning(row) -> list[str]:
    """The "Внимание" block: the model's schedule or location remark and the prompt-injection flag."""
    parts = [x for x in (row["issue"], row["flag"]) if x]
    return ["", f"⚠️ <b>Внимание:</b> {e('. '.join(parts))}"] if parts else []


def _resume_block(text: str) -> list[str]:
    """resume_checklist() gives plain lines: a heading, then one ✓ or ✗ line per resume."""
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return ["", f"📄 <b>{e(lines[0].rstrip(':'))}</b>"] + [e(x) for x in lines[1:]] if lines else []


def vacancy(row, stack_word: str, stack_label: str, format_names: dict, resume_text: str = "", form_answers: str = "") -> str:
    """A vacancy found on hh.ru, Habr Career, GetMatch or Trudvsem."""
    priority = "приоритет обычный" if row["priority"] == "normal" else "приоритет низкий"
    out = [f"💼 <b>{e(row['name'])}</b>", f"🏢 {e(row['employer'])} · 📍 {e(row['area'])} · 🎓 {e(row['experience'])}"]
    if row["work_format"]:
        out.append("🕘 Формат: " + e(", ".join(format_names.get(x, x) for x in row["work_format"].split(",") if x)))
    out += ["", _fit(row, f" · {priority}" + (f" · {e(stack_word)}: {e(stack_label)}" if stack_label else ""))]
    if row["reason"]:
        out.append(e(row["reason"]))
    out += _warning(row)
    if row["letter"]:
        out += ["", f"✍️ <b>Письмо</b> {COPY_HINT}", letter_pre(row["letter"])]
    out += ["", f"🔗 {e(row['url'])}"] + _resume_block(resume_text)
    if form_answers:
        out += ["", f"📝 <b>При отклике будет анкета.</b> Базовые ответы {COPY_HINT}", pre(form_answers)]
    return "\n".join(out)


def telegram_post(row, stack_word: str, stack_label: str, resume_text: str = "") -> str:
    """A job post from a public Telegram channel."""
    out = [f"📣 <b>Telegram @{e(row['employer'])}</b>", f"<b>{e(row['name'])}</b>", "",
           _fit(row, f" · {e(stack_word)}: {e(stack_label)}" if stack_label else "")]
    if row["reason"]:
        out.append(e(row["reason"]))
    out += _warning(row)
    out += ["", f"💬 <b>Пост:</b> {e(_post_text(row['snippet']))}", "", f"✍️ <b>Сообщение автору</b> <i>(в личные или по контактам из поста; нажмите на текст, чтобы скопировать)</i>", letter_pre(row["letter"]),
            "", f"🔗 {e(row['url'])}"] + _resume_block(resume_text)
    return "\n".join(out)


def target(row, kind: str, variant: str, reminder: bool = False, returned: bool = False) -> str:
    """A hidden-market target: a company the bot found, with a drafted first message (and a mail)."""
    out = []
    if reminder:
        out += [f"⏰ <i>Напоминание: вы писали {e(row['name'])}, ответа в базе нет. Если не ответили, можно написать ещё раз коротко.</i>", ""]
    if returned:
        out += ["↩️ <i>Вы отложили эту компанию, возвращаю карточку.</i>", ""]
    out += ["🎯 <b>Скрытый рынок</b>" + (f" · {e(kind)}" if kind else ""), f"<b>{e(row['name'])}</b>"]
    about = " ".join(p for p in (row["stack_hint"], row["summary"]) if p)
    if about:
        out += ["", e(about)]
    person = ", ".join(p for p in (row["contact_name"], row["contact_role"]) if p)
    contact = row["contact_value"] or f"не найден: /setcontact {row['id']} @username или почта"
    out += ["", f"🌐 Сайт: {e(row['site'])}", f"👤 Контакт: {e(contact)}" + (f" ({e(person)})" if person else "")]
    if variant:
        out.append(f"🎚 Вариант: {e(variant)}")
    if row["pitch"]:
        messengers = [n for n in ("Telegram", "WhatsApp") if n.lower() in (row["contact_channel"] or "").split("+")]
        label = "Сообщение в " + " или ".join(messengers) if row["mail_pitch"] and messengers else "Сообщение"
        out += ["", f"✉️ <b>{label}</b> {COPY_HINT}", letter_pre(row["pitch"])]
    if row["mail_pitch"]:
        out += ["", f"📧 <b>Письмо на почту</b> {COPY_HINT}", f"Тема: <code>{e(row['subject'])}</code>", pre(row["mail_pitch"])]
    return "\n".join(out)
