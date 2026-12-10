# job-autofinder

Personal job-search assistant. The bot polls several vacancy sources, screens each through an LLM, drafts a cover letter, sends a card to Telegram. A human sends the application manually; auto-apply is deliberately not built.

Details: [README.ru.md](../README.ru.md), [docs/deployment.md](../docs/deployment.md), [docs/model-choice.md](../docs/model-choice.md), [docs/bot-help.txt](../docs/bot-help.txt) (user guide).

## Three bot copies on one server

One VPS (ssh hosts `ja-root`, `ja-bot` in `~/.ssh/config`, IP 161.104.35.64) runs three independent copies. Each has its own Linux user, DB, hh.ru session, Telegram bot, cron.

| | Copy 1 | Copy 2 | Copy 3 |
|---|---|---|---|
| For | Flutter/Dart developer | marketing, ads, SMM, design (woman, no work experience) | photo, video, editing, SMM, content (woman) |
| User | `bot` | `bot2` | `bot3` |
| Dir | `/home/bot/job-autofinder` | `/home/bot2/job-autofinder` | `/home/bot3/job-autofinder` |
| Prompts | `prompts/flutter.yaml` | `prompts/marketing.yaml` | `prompts/creative.yaml` |
| Candidate profile | `data/profile.txt` | same | same |
| Button listener | `jobbot-listener.service` | `jobbot-listener2.service` | `jobbot-listener3.service` |
| Availability (MSK) | 07:00-16:00 | 07:00-14:00 | 02:00-13:00 |
| Cards/day (`limits.max_cards_per_day`) | none | none | 12 |
| "Resume for application" in card (`resumes`) | yes | no | no |
| Started | Oct 2026 | Oct 2026 | 25 Nov 2026 |

Common: Vladivostok time (UTC+10), cron `*/15 * * * *` → `deploy/run_pass.sh`, `7 * * * *` → `deploy/run_outreach.sh`. Night (22:00-05:59 MSK): vacancy pass once an hour, outreach off, unless the copy has `data/around_the_clock` (all three have it since 2026-12-10, so they run day and night). Freelance runs around the clock.

## Layout

In git (branch `main`, Conventional Commits):

- `jobbot/`: `run.py` (pass), sources `hh.py` `habr.py` `getmatch.py` `trudvsem.py` `tgchannels.py`, `filters.py` (hard filter before LLM), `llm.py`, `notify.py` (Telegram), `listener.py` (buttons, questionnaire replies), `store.py` (SQLite), `alerts.py`, `stats.py`, `candidates.py`, `settings.py`.
- `jobbot/outreach/`: "hidden market" search: catalogs, web, targets for personal letters.
- `jobbot/freelance/`: third section, freelance orders (now Kwork), copy 1 only. One file per marketplace in `adapters/` (returns `Order`); shared: `filters.py`, `run.py`, `orders.py` (table `orders`), `prompts.py` (default prompts), `conf.py` (settings, switches). Own cron `*/5` (`deploy/run_freelance.sh`, installed by `install_cron.sh <user> freelance`); commands `/freelance`, `/freelance_on`, `/freelance_off`, `/limit_orders`. Tests: `python -m unittest discover -s tests -t .`.
- `prompts/*.yaml`: prompt texts (`screen`, `letter`, `dm`, `answer`). Only `example.yaml` is in git; working `flutter.yaml`, `marketing.yaml`, `creative.yaml` exist only on the server.
- `deploy/`: `run_pass.sh`, `run_outreach.sh`, `install_cron.sh`, `jobbot-listener.service`.
- `tools/`: manual utilities `scan.py`, `llm_eval.py`, `collect_sample.py`, `rebuild_drafts.py`, `outreach_scan.py`.
- `config.example.yaml`, `.env.example`: templates.

Server only (`.gitignore`):

- `config.yaml`: per-copy settings: search queries, `prompts`, `availability_msk`, `location_note`, `description_signals`, `form_answers`, LLM budget.
- `.env`: secrets (tokens, DeepSeek key, contacts). Never read or print.
- `data/profile.txt`: candidate description. **Most important file**: letters and answers use only facts from it. Anything absent = "can't do": letters and DMs never mention it (no "haven't tried but ready to learn", owner's rule since 2026-12-06); a questionnaire answer to a direct question says no and names related experience, without "ready to learn".
- `data/freelance_profile.txt`: contractor profile for the orders section (services, cases, gaps, what not to mention). Separate from `profile.txt`, which is for job search and contains things not to tell clients. Example: `docs/freelance_profile.example.txt`.
- `data/jobs.sqlite` (state), `descriptions.json`, `sources.json` (enabled sources), `run.log`, `outreach.log`, `run.lock`.
- `.venv/`.

Server dirs are NOT git repos: code is copied by hand, so every change must be applied to all three (`bot`, `bot2`, `bot3`). Cron starts a fresh process each time, no restart needed; `listener.py` needs `systemctl restart jobbot-listener` / `jobbot-listener2` / `jobbot-listener3`.

## Changing candidate data

1. Skills, projects, education, gaps: `data/profile.txt` of that copy. Back up first as `profile.txt.bak-YYYYMMDD` next to it.
2. Tone rules, fit criteria: `prompts/<name>.yaml`.
3. Search, cities, sources, hours, budget: `config.yaml`.
4. The profile comes from the person's real skills and is approved by them. Invent nothing; the phrase "commercial experience" is forbidden for copy 2.

## Rules

- Logs: read-only (`tail data/run.log`, `journalctl -u jobbot-listener2`). Use ssh-mcp `<name>-ro` profiles (no confirmations); if ssh-mcp is unavailable, reading via the ssh host is OK, writing only on explicit request.
- **All three copies at once.** Any change to how the bot works (code, scripts, cron, schedules, switches, limits, config settings) goes to `bot`, `bot2` and `bot3` together, never to one copy only. Don't ask "only for you or for everyone?". Exceptions: a person's own data (`profile.txt`, the content of their prompts, search queries) and features only one copy has (freelance, copy 1).
- **Deploy right away.** Once the change is done (and tests pass, if there are any), deploy it to the server without asking "выкатить?": back up each file first (`*.bak-YYYYMMDD`), then copy and check it works there. Report afterwards what was deployed and where.
- Owner's rule since 2026-12-10, after a change was made for one copy only and he had to ask again.
- Don't touch network/proxy the user's session depends on.
- No em dash or en dash (— –) in code or texts, only hyphen and commas (bot letter requirement).
- Exception: offers to clients in `jobbot/freelance/` use the en dash, never the em dash (owner's decision, from his portfolio-kit rule). In source, write it as an escape (`chr(0x2013)` or `\u2013`), not the literal character.
- Freelance matters (rates, cases, what may be said to clients, price formula, privacy filter) are settled, don't re-ask: `C:\programming\portfolio-kit\CLAUDE.md` and Obsidian `02 Areas/Карьера/Фриланс/`. Client texts are built from `data/freelance_profile.txt`, not `profile.txt`.
- Never read, copy or commit secrets (`.env`, tokens, keys).

## Not in the repo

Working `prompts/flutter.yaml`, `marketing.yaml`, `creative.yaml`, `config.yaml` and profiles live only on the server. Add copies to the repo only on request and without secrets.
