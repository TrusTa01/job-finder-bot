"""Telegram cards of vacancies, channel posts and hidden-market targets, as HTML: emoji per section and bold headings. Every text the
person edits and sends (a letter, a message, a mail) is NOT in the card: it goes as its own plain message right under it
(see *_texts below and notify.send_texts), so it copies and pastes as plain text, without the code-block look. Pure formatting: no
config, no network, so tests can import it. Everything that came from outside is escaped. Send the cards with parse_mode="HTML".
The freelance order card has its own module (freelance/card.py) with the same conventions."""
from html import escape

from .text import clip, tidy_paragraphs

POST_SHOWN = 800       # characters of a channel post shown in its card
POST_OLD_CAP = 500     # older posts were saved cut at exactly this length, in the middle of a word

COPY_HINT = "<i>(отдельным сообщением ниже, копируется как обычный текст)</i>"
FITS = {"yes": "🟢 Подходит", "maybe": "🟡 Возможно"}


def e(value) -> str:
    return escape(str(value if value is not None else ""), quote=False)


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
        out += ["", f"✍️ <b>Письмо</b> {COPY_HINT}"]
    out += ["", f"🔗 {e(row['url'])}"] + _resume_block(resume_text)
    if form_answers:
        out += ["", f"📝 <b>При отклике будет анкета.</b> Базовые ответы {COPY_HINT}"]
    return "\n".join(out)


def vacancy_texts(row, form_answers: str = "") -> list[str]:
    """The texts of a vacancy card, in the order the card names them: the letter, then the basic answers for the questionnaire."""
    letter = tidy_paragraphs(row["letter"])  # old letters were saved in whatever layout the model chose
    return [t for t in (letter, form_answers) if t and t.strip()]  # the answers are "question: answer" lines: left as they are


def _post_text(snippet) -> str:
    """The post text for the card: cut at a word with "…" (a post saved with the old 500-character cut gets the same treatment)."""
    snippet = snippet or ""
    return clip(snippet, POST_OLD_CAP - 1 if len(snippet) == POST_OLD_CAP else POST_SHOWN)


def telegram_post(row, stack_word: str, stack_label: str, resume_text: str = "") -> str:
    """A job post from a public Telegram channel."""
    out = [f"📣 <b>Telegram @{e(row['employer'])}</b>", f"<b>{e(row['name'])}</b>", "",
           _fit(row, f" · {e(stack_word)}: {e(stack_label)}" if stack_label else "")]
    if row["reason"]:
        out.append(e(row["reason"]))
    out += _warning(row)
    out += ["", f"💬 <b>Пост:</b> {e(_post_text(row['snippet']))}", "", f"✍️ <b>Сообщение автору</b> <i>(в личные или по контактам из поста; отдельным сообщением ниже, копируется как обычный текст)</i>",
            "", f"🔗 {e(row['url'])}"] + _resume_block(resume_text)
    return "\n".join(out)


def telegram_post_texts(row) -> list[str]:
    letter = tidy_paragraphs(row["letter"])
    return [letter] if letter else []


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
        label = "Сообщение в Telegram" if row["mail_pitch"] else "Сообщение"
        out += ["", f"✉️ <b>{label}</b> {COPY_HINT}"]
    if row["mail_pitch"]:
        out += ["", f"📧 <b>Письмо на почту</b> {COPY_HINT}", f"Тема: <code>{e(row['subject'])}</code>"]
    return "\n".join(out)


def target_texts(row) -> list[str]:
    """The chat message, then the e-mail letter (the subject stays in the card as a one-line <code>)."""
    return [t for t in (tidy_paragraphs(row["pitch"]), row["mail_pitch"]) if t and t.strip()]  # the mail ends with signature lines: kept as saved
