"""Rebuild the drafts you have not used yet, after a change to the prompts or the profile.

For each stored vacancy with a letter and without the ✅ mark it asks the LLM again, saves the new text and sends
the card once more, marked as updated. Cards already marked ✅ are never touched.
A vacancy that the current config would reject (for example a DevOps title) is not rebuilt: its card is removed and
the vacancy is marked ✕, so /restore brings it back. Hidden-market targets you have not written to are rebuilt too.
Open freelance orders (card shown or snoozed, bids not closed) are screened and bid again when the section is on;
an order the new screening rejects loses its card. --last N takes the N newest of all sections together.
Usage (on the server, from the project folder):
    python -m tools.rebuild_drafts --dry-run      # how many drafts would be rebuilt, nothing sent
    python -m tools.rebuild_drafts                # rebuild and send
    python -m tools.rebuild_drafts --ids hh-id1 tg:channel/12   # only these vacancy ids (targets and orders are skipped)
    python -m tools.rebuild_drafts --last 7       # the 7 newest of everything open: vacancies, hidden market and orders together
    python -m tools.rebuild_drafts --days 3       # only what was first seen in the last 3 days, in all sections
Every vacancy without a ✅ or ✕ counts as still open, including ones you simply ignored; the new card asks about it again.
--days keeps old unanswered ones from coming back.
An old card is removed only after its new text is written. Telegram cannot delete cards older than 48 hours or cards
sent before message ids were stored: those stay in the chat (the older ones get a short "updated" mark instead).
"""
import argparse

import time

from jobbot import candidates, hh, limits, llm, notify, settings, store
from jobbot.filters import CFG, _has
from jobbot.outreach import conf, discover, targets

_BUDGET = {"hit": False}  # set when the run stopped at the daily limit, so the summary says so


def _description(row, cache: dict) -> str:
    """Full text when it is known (hh vacancies are cached); otherwise the snippet or the reason the LLM gave."""
    if str(row["id"]).isdigit():
        return cache.get(str(row["id"]), "") or (row["reason"] or "")
    return row["snippet"] or row["reason"] or ""


def _entry(row) -> dict:
    return {
        "id": row["id"], "name": row["name"], "employer": {"name": row["employer"]},
        "area": {"name": row["area"]}, "experience": {"name": row["experience"]}, "work_format": [], "salary": None,
    }


def _retire_old_card(row, note: str = "Письмо обновлено, новая карточка ниже.") -> None:
    """Remove the card the user already has: delete it if Telegram allows (under 48 hours), otherwise replace its text.
    Deletion is always tried first: notified_at is the first show, and a card returned later (Позже, the snoozed question)
    keeps it, so its age says nothing about the message in the chat. Cards sent before message ids were stored have no id
    and stay in the chat."""
    if not row["message_id"]:
        return
    target = {"chat_id": settings.get("TELEGRAM_CHAT_ID"), "message_id": row["message_id"]}
    if notify.call_api("deleteMessage", target).get("ok"):
        return
    notify.call_api("editMessageText", {**target, "text": note, "reply_markup": {"inline_keyboard": []}})


def _rejected_now(row) -> bool:
    """True when the current config would not let this vacancy through: a stop role in the title without Flutter/Dart,
    or a DevOps stack set by the screening. Mirrors the title rules of filters.evaluate."""
    title = (row["name"] or "").lower()
    if _has(title, CFG["title_signals"]):
        return False
    return row["stack"] == "devops" or _has(title, CFG["stop_roles_keywords"])


def _pick(sections: dict, last: int | None, days: int | None) -> dict:
    """One choice over all sections together (vacancies, hidden market, orders): only what was first seen in the last
    `days` days, then the `last` latest cards of everything, whatever section they are in. Each section stays oldest first.
    "Latest" is the newest card in the chat (by its message id, one chat for all sections), not the newest find: a
    hidden-market target still waiting in the queue has no card, and rebuilding it would change nothing the user can see."""
    cut = time.time() - days * 86400 if days else 0
    seen = lambda r: r["first_seen"] or 0
    sections = {k: sorted((r for r in rows if seen(r) >= cut), key=seen) for k, rows in sections.items()}
    if not last:
        return sections
    shown = lambda r: (r["message_id"] if "message_id" in r.keys() else None) or 0
    newest = sorted(((shown(r), k, i) for k, rows in sections.items() for i, r in enumerate(rows) if shown(r)), reverse=True)[:last]
    keep = {(k, i) for _, k, i in newest}
    return {k: [r for i, r in enumerate(rows) if (k, i) in keep] for k, rows in sections.items()}


def _target_rows(db) -> list:
    """Hidden-market targets the user has not written to and that have a text."""
    return db.execute("SELECT * FROM targets WHERE status IN ('drafted', 'notified') AND (pitch <> '' OR mail_pitch <> '') ORDER BY id").fetchall()


def _rebuild_targets(db, profile: str, rows, dry_run: bool) -> tuple[int, int, int]:
    """Hidden-market targets the user has not written to: collect the contacts again from the site, then draft the chat message
    and the e-mail letter again.
    A target whose card was already sent gets a new card (the old one is removed); a target still waiting for its
    card only gets the new text and goes out in the usual daily flow."""
    print(f"targets to rebuild: {len(rows)}")
    if dry_run:
        return 0, 0, 0
    cfg = conf.cfg()
    done = failed = quiet = 0
    for row in rows:
        if _cancelled():
            break
        if store.spend_last_day(db) >= limits.budget_usd(db):
            print("stopped: daily LLM budget reached")
            _BUDGET["hit"] = True
            break
        row = discover.refresh_contacts(db, row)  # a contact found since (the contacts page, WhatsApp) changes which texts are written
        variant = cfg["pitch_variants"].get(row["kind"], "contract")
        try:
            chat, mail = targets.wants(row)
            pitch = subject = mail_pitch = ""
            if chat:
                pitch, _, usage = llm.write_pitch(profile, dict(row), variant)
                store.log_usage(db, *usage)
            if mail:
                letter, subject, usage = llm.write_pitch(profile, dict(row), variant, mail=True)
                mail_pitch = conf.signed(letter)
                store.log_usage(db, *usage)
        except RuntimeError:
            failed += 1
            continue
        was_sent = row["status"] == "notified"
        targets.set_pitch(db, row["id"], pitch, variant, subject, mail_pitch)
        done += 1
        if not was_sent:
            quiet += 1  # only the text changed: the card has not been sent yet and comes in the usual daily flow
            continue
        _retire_old_card(row)
        fresh = targets.get(db, row["id"])
        message_id = notify.send_card("🔄 <i>Обновлено: сообщение написано заново по новым правилам</i>\n\n" + notify.format_target(fresh), markup=notify.target_markup(row["id"]), parse_mode="HTML")
        if message_id is not None:
            targets.mark_returned(db, row["id"], message_id)
    return done, failed, quiet


def _open_orders(db):
    """Freelance orders whose card is out and still waits for an answer: shown (notified) or snoozed (later), bids not
    closed. Sent, dead, skipped, expired and filtered ones are never touched. None when the freelance section is off
    or has no profile (copies 2 and 3)."""
    from jobbot.freelance import conf as fconf, filters as ffilters
    if not fconf.enabled(db) or not fconf.load_profile():
        return None
    rows = db.execute("SELECT * FROM orders WHERE status IN ('notified', 'later') ORDER BY created DESC").fetchall()
    return [r for r in rows if not ffilters.closed(r["expires"])]


def _rebuild_orders(db, rows) -> tuple[int, int, int]:
    """Screen each open order again and write its bid by the current rules. A shown card is replaced by a new one that keeps
    the old show time, so it does not take a slot of the daily card limit; a snoozed order only gets the new text and comes
    back at its time. An order the new screening rejects loses its card and becomes skipped. Each order is read again just
    before and after the model call: the user's buttons and the freelance cron may have moved it while the rebuild ran.
    Returns (rebuilt, failed, removed)."""
    from jobbot.freelance import conf as fconf, filters as ffilters, orders, run as frun
    profile, cfg = fconf.load_profile(), fconf.cfg()
    still_open = lambda r: r is not None and r["status"] in ("notified", "later") and not ffilters.closed(r["expires"])
    done = failed = removed = 0
    for old in rows:
        if _cancelled():
            break
        if store.spend_last_day(db) >= limits.budget_usd(db):
            print("stopped: daily LLM budget reached")
            _BUDGET["hit"] = True
            break
        row = orders.get(db, old["id"])
        if not still_open(row):
            continue  # sent, dismissed or closed since the list was made
        try:
            fields = frun.draft_order(db, row, profile, cfg)
        except RuntimeError:
            failed += 1
            continue
        status = fields.pop("status")
        if status == "skipped" and fields.get("fit") != "no":
            failed += 1  # the model wrote no bid: the old card and text stay
            continue
        row = orders.get(db, row["id"])
        if not still_open(row):
            continue  # the user answered it while the model was writing
        if status == "skipped":
            orders.update(db, row["id"], status="skipped", **fields)
            if row["status"] == "notified":
                _retire_old_card(row, "Заказ убран: по новым правилам он не подходит.")
            removed += 1
            continue
        orders.update(db, row["id"], **fields)
        done += 1
        if row["status"] == "later":
            continue
        _retire_old_card(row, "Отклик обновлён, новая карточка ниже.")
        message_id = notify.send_card("🔄 <i>Обновлено: отклик написан заново по новым правилам</i>\n\n" + notify.format_order(orders.get(db, row["id"])),
                                      markup=notify.order_markup(row["id"], row["url"]), parse_mode="HTML")
        if message_id is not None:
            orders.update(db, row["id"], message_id=message_id)  # notified_at stays: a rebuilt card is not a new one for the limit
    return done, failed, removed


CANCEL = settings.DATA_DIR / "rebuild.cancel"    # the "Отменить" button writes its message id here; that run stops between two cards
REPLACE = settings.DATA_DIR / "rebuild.replace"  # every /rebuild writes its start time here; any run started earlier stops between two cards
# this run: its "rebuild started" message id and start time (--msg, --started from the listener); ran: it got the lock and worked
_RUN = {"msg": "", "started": 0, "ran": False}


def _read(path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _replaced() -> bool:
    """A newer /rebuild has started: this run makes way for it. The file only ever grows, so no stop request is lost,
    and it never stops the newest run. A run started by hand (no --started) is never replaced."""
    newest = _read(REPLACE)
    return bool(_RUN["started"]) and newest.isdigit() and int(newest) > _RUN["started"]


def _cancelled() -> bool:
    """The cancel button of this run's message was pressed, or a newer /rebuild took over."""
    return (bool(_RUN["msg"]) and _read(CANCEL) == _RUN["msg"]) or _replaced()


RETRY_PAUSES = (0, 5, 15, 40)  # Telegram goes through a proxy that drops now and then: the end of a run must still reach the chat


def _api_retry(method: str, payload: dict) -> dict:
    """A Telegram call that is tried again after a pause when there was no answer at all (no connection).
    An answer, even a refusal, is returned at once."""
    for pause in RETRY_PAUSES:
        time.sleep(pause)
        answer = notify.call_api(method, payload)
        if answer:
            return answer
    return {}


def _send(text: str) -> None:
    """The run's summary, tried again like _api_retry when Telegram is out of reach."""
    for pause in RETRY_PAUSES:
        time.sleep(pause)
        if notify.send(text):
            return


def _close_cancel_button() -> None:
    """This run's "rebuild started" message with the cancel button is deleted once the run is over."""
    try:
        db = store.connect()
        if _RUN["ran"] and not _replaced():  # the newest run is over: the listener's double-tap guard must not block the next /rebuild
            store.set_meta(db, "rebuild_started", "0")
        if _RUN["msg"] and _read(CANCEL) == _RUN["msg"]:
            CANCEL.unlink(missing_ok=True)  # the flag was for this run
        if _RUN["msg"]:
            target = {"chat_id": settings.get("TELEGRAM_CHAT_ID"), "message_id": int(_RUN["msg"])}
            if not _api_retry("deleteMessage", target).get("ok"):  # cannot be deleted (or no connection at all): at least take the button away
                _api_retry("editMessageReplyMarkup", {**target, "reply_markup": {"inline_keyboard": []}})
    except Exception:
        pass  # a stale button is harmless: pressing it says the rebuild is over


def _single_run(wait: bool):
    """Only one rebuild at a time: two at once rewrite and delete each other's cards and pay the model twice.
    Returns the open lock file (keep it alive until the end of the run), or None when another rebuild holds the lock.
    wait=True (a new /rebuild from the chat): the listener has asked the old run to stop, so wait until it lets go."""
    try:
        import fcntl
    except ImportError:  # Windows: no locking, the tool is only run on the server
        return open(settings.DATA_DIR / "rebuild.lock", "w")
    lock = open(settings.DATA_DIR / "rebuild.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    except BlockingIOError:
        return None
    return lock


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="only count the drafts, call nothing")
    parser.add_argument("--ids", nargs="*", help="rebuild only these vacancy ids")
    parser.add_argument("--last", type=int, help="rebuild only the N newest of everything open (vacancies, hidden market and orders together)")
    parser.add_argument("--days", type=int, help="rebuild only what was first seen in the last N days, in all sections (older ones you never answered stay as they are)")
    parser.add_argument("--msg", default="", help="id of the chat message with this run's cancel button (set by the listener)")
    parser.add_argument("--started", type=int, default=0, help="start time the listener wrote to rebuild.replace (a newer one stops this run)")
    parser.add_argument("--wait", action="store_true", help="if another rebuild is running, wait for it to stop instead of quitting")
    args = parser.parse_args()
    _RUN["msg"], _RUN["started"] = args.msg, args.started

    lock = None if args.dry_run else _single_run(args.wait)
    if lock is None and not args.dry_run:
        print("another rebuild is already running: this one does nothing")
        return
    if not args.dry_run:
        _RUN["ran"] = True
        if _read(CANCEL) and _read(CANCEL) != _RUN["msg"]:
            CANCEL.unlink(missing_ok=True)  # a flag left for an earlier run must not stop this one
    db = store.connect()
    profile = candidates.load_profile()
    if not profile:
        raise SystemExit("No data/profile.txt: nothing to write from.")
    rows = db.execute(
        "SELECT * FROM vacancies WHERE letter IS NOT NULL AND letter <> '' AND applied_at IS NULL "
        "AND status IN ('ready', 'notified') ORDER BY first_seen"
    ).fetchall()
    if args.ids:
        rows = [r for r in rows if r["id"] in set(args.ids)]
    whole = not args.ids  # the summary goes to the chat; --ids names vacancies only, so the other sections are left alone
    targets_too = whole
    open_orders = _open_orders(db) if whole else None  # None: the section is off here
    chosen = _pick({"vacancies": rows, "targets": _target_rows(db) if whole else [], "orders": open_orders or []}, args.last, args.days)
    rows, target_rows = chosen["vacancies"], chosen["targets"]
    if open_orders is not None:
        open_orders = chosen["orders"]
    rejected = [r for r in rows if _rejected_now(r)]
    rows = [r for r in rows if not _rejected_now(r)]
    print(f"drafts to rebuild: {len(rows)}, to remove (rejected by the current config): {len(rejected)}")
    t_done = t_failed = t_quiet = 0
    o_done = o_failed = o_removed = 0
    if open_orders is not None:
        print(f"orders to rebuild: {len(open_orders)}")
    if args.dry_run:
        if targets_too:
            _rebuild_targets(db, profile, target_rows, True)
        return
    for row in rejected:
        store.mark_dismissed(db, row["id"])
        _retire_old_card(row, "Вакансия убрана: не подходит под текущие критерии. Вернуть: /restore.")

    cache = hh.load_cache()
    done = failed = 0
    for row in rows:
        if _cancelled():
            break
        if store.spend_last_day(db) >= limits.budget_usd(db):
            print("stopped: daily LLM budget reached")
            _BUDGET["hit"] = True
            break
        try:
            letter, usage = llm.write_letter(
                profile, _entry(row), _description(row, cache), row["issue"] or "",
                direct_message=str(row["id"]).startswith("tg:"),
            )
            store.log_usage(db, *usage)
        except RuntimeError:
            failed += 1
            continue
        db.execute("UPDATE vacancies SET letter=? WHERE id=?", (letter, row["id"]))
        db.commit()
        _retire_old_card(row)
        fresh = db.execute("SELECT * FROM vacancies WHERE id=?", (row["id"],)).fetchone()
        message_id = notify.send_card("🔄 <i>Обновлено: письмо написано заново по новым правилам</i>\n\n" + notify.format_vacancy(fresh), row["id"], parse_mode="HTML")
        if message_id is not None:
            store.mark_notified(db, row["id"], message_id)
        done += 1
    if targets_too and not _cancelled():  # after the vacancies: the daily limit must not leave the vacancies old
        t_done, t_failed, t_quiet = _rebuild_targets(db, profile, target_rows, False)
    if open_orders and not _cancelled() and not _BUDGET["hit"]:
        o_done, o_failed, o_removed = _rebuild_orders(db, open_orders)
    orders_part = f"; заказы обновлено {o_done}, не удалось {o_failed}, убрано как неподходящие {o_removed}" if open_orders else ""
    if not rows and not t_done and not o_done and not o_removed:
        if whole:
            _send(f"Пересобирать нечего. Убрано вакансий, не подходящих под критерии: {len(rejected)}"
                        + (", открытых заказов нет" if open_orders is not None and not open_orders else "") + ".")
        return
    print(f"rebuilt: {done}, failed: {failed}")
    head = "Пересборка остановлена: достигнут суточный лимит расходов на ИИ (поднять: /limit_budget). Сделано:" if _BUDGET["hit"] else "Пересборка готова:"
    if _replaced():
        _send(f"Прошлая пересборка остановлена, вместо неё идёт новая. Прошлая успела обновить вакансий {done}"
                    + (f", скрытый рынок {t_done}" if targets_too else "") + (f", заказы {o_done}" if open_orders else "") + ".")
    elif _cancelled():
        _send(f"Пересборка отменена: вакансий обновлено {done}" + (f", скрытый рынок обновлено {t_done}" if targets_too else "") + (f", заказы обновлено {o_done}" if open_orders else "") + ". Остальные остались как были.")
    elif whole:
        _send(
            f"{head} вакансий обновлено {done}, не удалось {failed}; скрытый рынок обновлено {t_done}, не удалось {t_failed}"
            + (f" (из них {t_quiet} ещё не отправлялись: у них новый текст, карточка придёт в обычном порядке)" if t_quiet else "") + orders_part + "; "
            f"убрано по текущим критериям {len(rejected)} (вернуть: /restore). "
            "Карточки старше 48 часов Telegram не даёт удалить: вместо них стоит короткая отметка."
        )


if __name__ == "__main__":
    try:
        main()
    finally:
        _close_cancel_button()
