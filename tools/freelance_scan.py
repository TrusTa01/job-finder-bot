"""Manual check of the freelance section: read the exchanges, show what passes the hand-made filter and why the rest does not.
Sends nothing to Telegram and writes nothing to the database. With --llm N the first N orders that pass are also screened and
get a draft bid (needs data/freelance_profile.txt and DEEPSEEK_API_KEY; costs a few cents).

Usage: python -m tools.freelance_scan [--exchange kwork] [--llm 3] [--all]
"""
import argparse
import time

from jobbot import llm
from jobbot.freelance import attachments, conf, filters, guard, run
from jobbot.freelance.adapters import AdapterError, adapters


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--exchange", default="", help="one exchange (default: all that exist)")
    ap.add_argument("--llm", type=int, default=0, metavar="N", help="screen and write a bid for the first N orders that pass")
    ap.add_argument("--files", action="store_true", help="orders with files first; the files are downloaded, scanned and read (needs KWORK_COOKIE and ClamAV)")
    ap.add_argument("--all", action="store_true", help="also list the orders the filter drops")
    args = ap.parse_args()
    cfg = conf.cfg()
    profile = conf.load_profile() if args.llm else None
    if args.llm and not profile:
        raise SystemExit("data/freelance_profile.txt not found")
    passed = []
    for name, adapter in adapters().items():
        if args.exchange and name != args.exchange:
            continue
        try:
            fresh = adapter.fetch(cfg)
        except AdapterError as e:
            print(f"{adapter.LABEL}: ERROR {e}")
            continue
        print(f"{adapter.LABEL}: {len(fresh)} orders")
        for o in fresh:
            reason = filters.skip_reason(o, cfg)
            age = (time.time() - o.created) / 3600
            if reason and not args.all:
                continue
            print(f"  {'-' if reason else '+'} [{o.category}] {o.title[:70]} | {o.budget or '?'} rub | {age:.0f} h | {reason or 'passes'}")
            if not reason:
                passed.append(o)
    if args.files:
        passed.sort(key=lambda o: not o.files)
    for o in passed[: args.llm]:
        order = {"title": o.title, "text": o.text, "budget": o.budget, "days": o.days, "exchange": o.exchange}
        if o.files:
            order["attach_note"], order["attach_text"] = attachments.process(o.files) if args.files else ("файлы не читал (нет --files)", "")
            print("\nFILES:", order["attach_note"])
        verdict, _ = llm.screen_order(profile, order)
        print("\n###", o.title, "\n", verdict)
        if verdict.get("fit") in ("yes", "maybe"):
            kind = verdict.get("kind") if verdict.get("kind") in run.KINDS else "other"
            price = filters.price_range(kind, verdict.get("hours_min"), verdict.get("hours_max"), cfg)
            bid, _, _ = llm.write_bid(profile, order, run._estimate(price, run._text_list(verdict.get("hidden")), str(verdict.get("question") or "")))
            print("\n" + bid)
            print("\nGUARD:", guard.bid_problems(bid, f"{o.title} {o.text}") or "ok", "| ORDER TEXT ADDRESSES AI:", llm.suspicious(o.text), "| CHECK:", verdict.get("check") or "-")


if __name__ == "__main__":
    main()
