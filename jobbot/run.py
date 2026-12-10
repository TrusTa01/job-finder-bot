"""One pass: search -> hard filter -> LLM screening -> cover letter -> store -> Telegram.

Nothing is applied automatically: the report carries the vacancy link and a draft letter.
Problems (hh unreachable, model failing, crash) are reported to Telegram; see alerts.py.
Usage: python -m jobbot.run [--days N] [--limit N] [--no-notify]
"""
import argparse
import sys
from datetime import datetime, timezone

from . import alerts, getmatch, habr, hh, limits, llm, notify, snoozed, stats, store, tgchannels, trudvsem
from .filters import CFG, NEEDS_DESCRIPTION, evaluate, in_office_city, priority_after_screen, source_on, sources_problem
from .settings import PROFILE_PATH


def cap_reached(db) -> bool:
    """The daily card cap (/limit_cards or limits.max_cards_per_day) is set and that many cards went out in the last 24 hours."""
    cap = limits.cards_per_day(db)
    return bool(cap) and store.cards_last_day(db) >= cap


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=CFG["search"]["period_days"])
    ap.add_argument("--limit", type=int, default=8, help="max new vacancies sent to the LLM in this run")
    ap.add_argument("--no-notify", action="store_true", help="store results but do not send to Telegram")
    args = ap.parse_args()
    alerts.enabled = not args.no_notify

    if not PROFILE_PATH.exists():
        raise SystemExit(f"{PROFILE_PATH} not found: write your candidate profile there first")
    profile = PROFILE_PATH.read_text(encoding="utf-8")

    db = store.connect()
    now = datetime.now(timezone.utc)
    month_key = f"{now.year}-{now.month:02d}"
    if now.day == 1 and store.get_meta(db, "monthly_sent", "") != month_key:  # monthly figures, once
        if not args.no_notify:
            notify.send(stats.month(db, *stats.previous_month(now)))
        store.set_meta(db, "monthly_sent", month_key)
    if store.get_meta(db, "paused", "0") == "1":  # /stop in the chat; /start resumes
        print("paused: send /start in the chat to resume the search")
        return
    resent = 0
    if not args.no_notify:
        try:
            snoozed.check(db)  # snoozed cards of a switched-off hidden market or freelance section: they have no pass of their own
        except Exception as e:  # noqa: BLE001 - a failed question must not stop the vacancy pass
            print(f"snoozed check failed: {type(e).__name__}")
    if not args.no_notify:
        # Retry reports that failed earlier (for example while the proxy was down), oldest first
        for row in store.due_later(db):  # Позже ⏳: the snoozed card comes back
            if cap_reached(db):
                break
            message_id = notify.send_card(notify.format_vacancy(row), row["id"], parse_mode="HTML")
            if message_id is None:
                break
            store.mark_notified(db, row["id"], message_id)
            resent += 1
        for row in db.execute("SELECT * FROM vacancies WHERE status='ready' ORDER BY first_seen").fetchall():
            if cap_reached(db):
                break  # the rest stays 'ready' and goes out when the 24-hour window frees a slot
            message_id = notify.send_card(notify.format_vacancy(row), row["id"], parse_mode="HTML")
            if message_id is None:
                break  # Telegram is unreachable, try again next run
            store.mark_notified(db, row["id"], message_id)
            resent += 1

    known = store.known_ids(db)
    config_problem = sources_problem()
    if config_problem:
        alerts.problem(db, "config", config_problem)
    else:
        alerts.recovered(db, "config", "раздел sources в config.yaml исправлен.")

    found = hh.search_all(args.days) if source_on("hh") else {}
    hh_on = bool(found)  # False when hh is switched off or returned nothing; the other sources still run
    if source_on("hh"):
        if found:
            alerts.recovered(db, "hh", "связь с hh.ru работает.")
        else:
            # A 30-day search never legitimately returns nothing, so hh is unreachable or the session expired
            alerts.problem(
                db, "hh",
                "hh.ru не вернул ни одной вакансии: сессия могла истечь или hh недоступен. " + alerts.HH_HELP,
            )
            print("no vacancies returned by hh")
    else:  # switched off: drop alert states left from before, so they do not suppress a later alert
        for key in ("hh", "hh_desc"):
            store.set_meta(db, f"alert_active_{key}", "0")

    new = sorted((v for v in found.values() if v["id"] not in known), key=lambda v: v["published_at"], reverse=True)
    cache = hh.load_cache() if hh_on else {}
    counts = {"found": len(found), "new": len(new), "filtered": 0, "screened_out": 0, "duplicate": 0, "ready": 0, "sent": 0, "resent": resent, "errors": 0, "hh_errors": 0}
    processed = 0
    for v in new:
        verdict = evaluate(v)
        if verdict.reason == NEEDS_DESCRIPTION:
            try:
                verdict = evaluate(v, hh.get_description(v["id"], cache))
            except RuntimeError:
                counts["hh_errors"] += 1  # not saved, so the next run retries it
                continue
        if verdict.skip:
            store.save_vacancy(db, v, "filtered", reason=verdict.reason)
            counts["filtered"] += 1
            continue
        if processed >= args.limit:
            break  # leave the rest unseen so the next run picks them up
        if not args.no_notify and cap_reached(db):
            break  # daily card cap: no LLM spend on vacancies that could not be sent now; they wait unseen
        budget = limits.budget_usd(db)
        if store.spend_last_day(db) >= budget:
            alerts.problem(
                db, "budget",
                f"достигнут суточный лимит расходов на ИИ (${budget:.2f} за 24 часа), разбор вакансий приостановлен "
                "до снижения расхода. Лимит меняется командой /limit_budget.",
            )
            break
        processed += 1  # every vacancy sent to the LLM counts toward --limit
        try:
            description = hh.get_description(v["id"], cache)
        except RuntimeError:
            counts["hh_errors"] += 1
            continue
        desc_hash = store.description_hash(description)
        original = store.find_repost(db, desc_hash, v.get("alternate_url"))
        if original:
            store.save_vacancy(db, v, "duplicate", desc_hash=desc_hash, reason=f"репост {original}")
            counts["duplicate"] += 1
            continue
        try:
            decision, usage = llm.screen(profile, v, description)
            store.log_usage(db, *usage)
            fit = decision.get("fit", "no")
            issue = decision.get("location_or_schedule_issue", "")
            flag = llm.injection_flag(description)
            check = " ".join(str(decision.get("check") or "").split())[:200].rstrip(". ")
            if check:  # the model caught an attention check the regex did not: the human must know it was not done
                flag = ". ".join(x for x in (flag, f"в вакансии есть просьба: {check}. Бот её не выполнял, впишите в отклик сами, если считаете нужным") if x)
            if in_office_city((v.get("area") or {}).get("name", "")):
                issue = ""  # same city: the time difference does not apply
            if fit == "no":
                store.save_vacancy(
                    db, v, "screened_out", verdict.priority, fit=fit, reason=decision.get("reason"),
                    stack=decision.get("stack"), desc_hash=desc_hash,
                )
                counts["screened_out"] += 1
                continue
            letter, usage = llm.write_letter(profile, v, description, issue)
            store.log_usage(db, *usage)
        except RuntimeError:
            counts["errors"] += 1  # not saved, so the next run retries it
            continue
        store.save_vacancy(
            db, v, "ready", priority_after_screen(fit, decision.get("required_grade"), issue), fit=fit, reason=decision.get("reason"),
            issue=issue, flag=flag, grade=decision.get("required_grade"), stack=decision.get("stack"), letter=letter, desc_hash=desc_hash,
        )
        counts["ready"] += 1
        if not args.no_notify:
            row = db.execute("SELECT * FROM vacancies WHERE id=?", (v["id"],)).fetchone()
            message_id = notify.send_card(notify.format_vacancy(row), v["id"], parse_mode="HTML")
            if message_id is not None:
                store.mark_notified(db, v["id"], message_id)
                counts["sent"] += 1
    if hh_on:
        hh.save_cache(cache)
        if counts["hh_errors"] and not (counts["ready"] or counts["screened_out"]):
            alerts.problem(
                db, "hh_desc",
                f"hh.ru не отдаёт описания вакансий (ошибок в этом запуске: {counts['hh_errors']}): сессия могла истечь. " + alerts.HH_HELP,
            )
        elif not counts["hh_errors"]:
            alerts.recovered(db, "hh_desc", "описания вакансий с hh.ru снова загружаются.")

    if counts["errors"] and not (counts["ready"] or counts["screened_out"]):
        alerts.problem(
            db, "llm",
            f"не удаётся получить ответ от модели DeepSeek (ошибок в этом запуске: {counts['errors']}). "
            "Проверьте ключ и баланс на сервере.",
        )
    elif counts["ready"] or counts["screened_out"]:
        alerts.recovered(db, "llm", "модель отвечает.")

    if not args.no_notify:
        # rare, so a simple link is enough; each source can be switched off in config.yaml (sources)
        # one broken source must not stop the others: its error is reported in the stats and the pass goes on
        for name, check, module in (("habr", habr.check, "habr"), ("getmatch", getmatch.check, "getmatch"),
                                    ("trud", trudvsem.check, "trudvsem"), ("tg", tgchannels.check, "telegram")):
            if not source_on(module):
                continue
            try:
                counts[name] = check(db)
            except Exception as e:  # noqa: BLE001 - reported below, the rest of the pass still runs
                counts[name] = f"error: {type(e).__name__}"

    alerts.heartbeat(db)
    print(counts, f"| total LLM spend: ${store.total_cost(db):.4f}")


def cli() -> None:
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001 - last line of defence, report and re-raise for the log
        alerts.enabled = "--no-notify" not in sys.argv
        try:
            alerts.problem(
                store.connect(), "crash",
                f"бот упал при запуске: {type(e).__name__}. Подробности в data/run.log на сервере.",
            )
        finally:
            raise


if __name__ == "__main__":
    cli()
