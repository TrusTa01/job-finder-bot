<div align="center">

# job-autofinder

**A personal job-search assistant. It watches job boards and aggregators, Telegram channels and the hidden market of companies without open vacancies, screens every vacancy with an LLM, drafts a short cover letter from my own profile and posts a card to Telegram. I read it, fix it and apply by hand.**

[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org)
[![SQLite](https://img.shields.io/badge/SQLite-state-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org)
[![DeepSeek](https://img.shields.io/badge/LLM-DeepSeek-4D6BFE)](docs/model-choice.md)
[![Telegram](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)](https://core.telegram.org/bots/api)
[![Deploy](https://img.shields.io/badge/runs%20on-cron%20·%20systemd-555)](docs/deployment.md)
[![gitleaks](https://img.shields.io/badge/CI-gitleaks-blue?logo=githubactions&logoColor=white)](.github/workflows/gitleaks.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Personal tool · runs on a VPS · prompts written for the Russian job market

<img src="https://raw.githubusercontent.com/TrusTa01/TrusTa01/main/assets/lang/seg-en-on.svg" alt="English"><a href="README.ru.md"><img src="https://raw.githubusercontent.com/TrusTa01/TrusTa01/main/assets/lang/seg-ru-off.svg" alt="Русский"></a>

</div>

## Demo

https://github.com/user-attachments/assets/31af579c-ebb3-4063-86d7-f51677731ece

> [!NOTE]
> The bot only prepares drafts. Sending an application is always a manual step: auto-apply is not built on purpose.

## Why

Reading a hundred postings to find the five that fit is slow, and generic cover letters do not work. The bot does the reading. It drops what clearly does not fit, asks a model for a verdict with a reason, and writes a short letter built only from facts in my profile. If a requirement is missing, the letter says so in one honest sentence instead of inventing a skill.

## What a card looks like

<div align="center">
<img src="docs/screenshots/card.en.png" width="320" alt="A vacancy card in Telegram: verdict, reason, draft letter, resume checklist and buttons"/>
</div>

A card from my copy of the bot, translated into English; the company name, avatar and vacancy link are placeholders. The model rated the vacancy `maybe` with low priority and explained why: Flutter is only part of the stack, PHP and Go are required. The letter names what matches and says plainly that PHP and Go are new to me, instead of claiming them.

## At a glance

| | |
|---|---|
| Code | 30 Python files, about 4,000 lines, no third-party framework |
| Where it looks | Job boards and aggregators, Telegram channels, the hidden market; each part is switched on and off from the chat |
| LLM cost | about $0.0005 per screened vacancy (`deepseek-flash`); a daily budget stops calls and sends an alert |
| State | one SQLite file: seen vacancies, LLM spend, button events, outreach targets |
| Runtime | cron every 15 minutes with random jitter and a lock file, plus a `systemd` service for buttons and commands |
| Chat commands | 21 |
| Copies in use | 3 independent copies on one VPS, for people in different fields |

## Features

### Search

- Several title and full-text queries per source, remote work by default. Office and hybrid vacancies pass only for cities listed in `office_cities`.
- On the first run the bot looks 30 days back, then takes only new vacancies. Job sites are read through their APIs or public pages, Telegram channels through their public web preview; new channels are added from the chat.
- Every source can be turned on and off with `/switch` in the chat. One failing source does not stop the others.

### Filtering before any model call

- Stop lists for roles and keywords, a seniority check (senior, lead and so on are skipped unless the text also says middle or junior), and an office check for posts that do not mention remote work.
- A generic title such as "Mobile developer" stays only when the description mentions the target stack.
- Salary never rejects a vacancy by default, it only changes the priority. One optional exception: a floor for full-time monthly rouble pay (`salary.min_monthly_rub`).
- Reposts of the same vacancy from another site are found by the description hash and dropped. A Telegram post that links to an already seen vacancy is skipped.

### LLM screening and drafts

- Screening returns strict JSON: a verdict (`yes` / `maybe` / `no`), the main stack, the required grade, and any permanent schedule or country restriction. A missing skill is not a reason to reject; only a wrong main stack is.
- Priority comes from the screening: "normal" for a clear fit with no restrictions, "low" for a partial fit, a higher grade, or a schedule or time-zone problem.
- The letter is a few sentences built only from `data/profile.txt`. The time-zone sentence appears only when it matters, and never for a vacancy in the candidate's own city.
- For a Telegram channel post the draft is a short personal message to the author instead of a letter.
- Prompts are YAML files (`screen`, `letter`, `dm`, `answer`) chosen in the config, so the same code serves other professions: the copies on the server search for people in different fields.
- The candidate's gender is set once in the config and changes the verb forms in buttons and letters (Откликнулся / Откликнулась).

### Telegram interface

- Buttons under every card: **Неинтересно ❌** (never shown again), **Откликнулся ✅** (counted in the statistics), **Позже ⏳** (the card comes back after a day).
- Questionnaires: if hh.ru shows that a vacancy has one, the card gets a warning and ready answers to the usual questions. Reply to the card with the employer's questions and the bot answers each one, the question in bold and the answer under it.
- Phone, Telegram and e-mail are placeholders for the model. The program fills them in from `.env` afterwards, so contacts never reach the LLM.
- Statistics for the month, the year and all time: applications, dismissed, interviews, offers, rejections, still waiting. An application older than 7 days without news counts as a rejection automatically. On the first day of each month the bot sends the previous month's summary.
- `/rebuild` rewrites the letters of every unmarked vacancy and replaces the old cards; `/restore N` brings back the last N dismissed cards; `/restore_later` returns every snoozed card at once.
- `/channels` and `/addchannel` manage the Telegram channels; a new channel is accepted only if its preview page shows posts.
- `/stop` pauses the search, `/start` resumes it. The bot deletes a command message once it is handled, so the chat stays clean.
- An optional daily cap on vacancy cards (`limits.max_cards_per_day`): the rest waits for the next day.
- `/help` and the first-start guide come from [docs/bot-help.txt](docs/bot-help.txt); the list of sources in it is built from the config.

### Alerts

- hh.ru unreachable or the session expired, descriptions not loading, the model failing, the daily budget reached, a crash. The same problem is reported at most once in six hours.
- One heartbeat message a day with the previous day's numbers.
- A card that could not be delivered is sent again on the next pass.

## Out of scope

- **Applying.** The bot never sends anything to an employer. Few vacancies in my field reach the bot (about one a day), so reading each letter is cheap, and sending is the step that carries the risk for the account.
- **Editing the resume per vacancy.** A resume on hh.ru is public and shared by every application, and a model could add a skill I do not have. Only the letter is tailored; instead, the card lists which of my resumes fits.
- **Tracking replies from recruiters.** Interviews and offers are marked by hand with `/interview` and `/offer`.

## Quick start

Requirements: Python 3.11+, an hh.ru account, a DeepSeek API key, a Telegram bot token.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                  # keys and tokens
cp config.example.yaml config.yaml    # queries, filters, sources, limits
mkdir -p data && nano data/profile.txt   # who the candidate is: the letters use only this
hh-applicant-tool authorize           # one-time hh.ru login, best on your own computer

python -m tools.scan                  # preview what the filter lets through, no LLM
python -m jobbot.run --no-notify --limit 3   # a dry pass: screen and store, nothing sent
```

Then schedule `deploy/run_pass.sh` in cron and install `deploy/jobbot-listener.service`. The full guide, including a second copy on the same server, is in [docs/deployment.md](docs/deployment.md).

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        S1[Job boards and aggregators]
        S2[Telegram channels]
    end
    S1 --> F
    S2 --> F
    F[Hard filter<br/>filters.py] --> D[(SQLite<br/>dedup + state)]
    D --> L[LLM screening<br/>+ draft<br/>llm.py]
    L --> N[Telegram card<br/>notify.py]
    N --> U[Me: read, edit, apply]
    U -- buttons, replies, commands --> B[Listener service<br/>listener.py]
    B --> D
    O[Hidden market<br/>optional, own cron] --> L
```

One pass of the vacancy pipeline (`jobbot/run.py`), started by cron:

```mermaid
flowchart TD
    A[cron: run_pass.sh<br/>jitter + flock] --> B{Paused, or daily<br/>card cap reached?}
    B -- yes --> Z[Stop]
    B -- no --> C[Resend undelivered cards]
    C --> E[Search the sources]
    E --> G[Skip seen vacancies and reposts]
    G --> H[Hard filter]
    H --> I{Daily LLM<br/>budget left?}
    I -- no --> J[Alert, stop screening]
    I -- yes --> K[Screen: JSON verdict]
    K -- fit --> M[Draft letter] --> P[Send card, store message id]
    K -- no --> Q[Store as screened out]
```

### Key decisions

**Cheap steps first.** The hard filter and the dedup run before the model, so tokens go only to plausible vacancies. `--limit` caps how many vacancies one pass sends to the LLM, so the 30-day backlog of the first run is spread over several passes.

**Config, not code.** Queries, stop words, prompts, sources, cities, limits and the candidate's working hours live in `config.yaml`. The code has no search criteria in it. New config keys are optional and checked on start, and a bad value is reported instead of crashing the pass.

**One shared step for every source.** The main job board has its own pass in `run.py`; everything else, the hidden market included, goes through `candidates.py`: the same budget check, screening, draft and card.

**Two processes, one database.** cron starts a fresh pass every time, so a code update needs no restart. The listener is a small long-polling service (about 30 MB of memory) that handles buttons and commands. `/rebuild` runs in a separate process so the listener stays responsive.

**Failure is visible.** Every external failure becomes an alert instead of a silent gap.

**Secrets stay out.** The Telegram token is part of its URL, so exception text and URLs are never printed. `.env`, `config.yaml` and `data/` are ignored by git, and gitleaks scans every push.

## Choosing the model

Before picking a model I labelled 22 real vacancies by hand (18 that passed the hard filter and 4 clearly unsuitable) and ran four setups on them:

| Setup | Good vacancies wrongly skipped | Bad ones wrongly passed | Cost | Time |
|---|---|---|---|---|
| flash, no reasoning | 0 | 0 | $0.012 | 40 s |
| flash, `low` | 0 | 0 | $0.040 | 147 s |
| pro, no reasoning | 0 | 0 | $0.043 | 81 s |
| pro, `low` | 0 | 0 (+2 JSON errors) | $0.087 | 353 s |

Screening turned out to be an easy task: the cheapest setup made the same decisions as the most expensive one. So screening uses `deepseek-flash` without reasoning, and letters use `deepseek-flash` with `low` reasoning, which ties them more closely to the vacancy and states gaps more honestly. The full notes are in [docs/model-choice.md](docs/model-choice.md); the evaluation script is `tools/llm_eval.py`.

DeepSeek was chosen partly for access: from the VPS in Russia other major LLM APIs return 403, while DeepSeek answers directly. Telegram goes through a SOCKS5 proxy (`socks5h`, so DNS also goes through it); hh.ru always goes directly.

## Untrusted text

Vacancy descriptions and company websites are written by strangers, and all of that text ends up in a prompt.

- **Vacancy text is data.** Invisible format characters (zero-width and similar) and control characters are removed before screening. A phrase that addresses an AI or tells it what to write is flagged on the card and never followed.
- **No skill comes from the vacancy.** The letter prompt forbids carrying requirements from the vacancy into the letter as if they were the candidate's skills; only the profile is a source of facts.
- **Polite and safe fetching** for the outreach part (`jobbot/outreach/web.py`): `robots.txt` is honoured with the `*` and `$` wildcards, hosts are rate limited, and the work a hostile `robots.txt` or page can cause is bounded. The bot connects only to public addresses validated in the same DNS answer, so a site cannot send it to `127.0.0.1` or a cloud metadata address; redirects are checked the same way.

## Direct outreach ("hidden market")

Optional, off by default, switched on with `/hidden on`. Instead of vacancies it looks for companies that might need the candidate even without an open position: studios, outsourcing firms, agencies.

1. **Discovery** (`outreach/discover.py`, `search.py`): queries are built from `profile_terms`, sent to Yandex Search API and, if a key is set, Serper (Google results); with `combine: true` the results are merged. Seed pages, ratings and employers from job sites can be added in the config. Pages are classified by the LLM as a company, a listing of companies or noise; listings and Telegram channels found along the way become new sources, reported once a day and removable with `/removesource`.
2. **Targets** (`outreach/targets.py`): one per domain, with a funnel: new, card sent, written, replied, not interesting. The contact is taken from the company site or set with `/setcontact`.
3. **Cards**: a first message drafted from the profile. A Telegram contact gets a short message; an e-mail contact gets a letter with a subject and a signature built by the code from the config and `PORTFOLIO_LINKS`. Buttons: **Написал ✅** (one reminder after a week), **Ответили 💬**, **Позже ⏳**, **Неинтересно ❌**.
4. **Limits**: `max_new_per_day` cards a day, `max_queries_per_day` paid search queries, and the same daily LLM budget as the vacancy pipeline. The daily summary says when the card cap is reached and when the next card comes.

It runs as its own cron job with its own lock and log, so it never slows the vacancy pass. `python -m tools.outreach_scan` previews it on a throwaway database without sending anything.

## A note on hh.ru

hh.ru closed its job-seeker API on 15 December 2025, so hh.ru is read through the third-party [hh-applicant-tool](https://github.com/s3rgeym/hh-applicant-tool), which presents itself as the official mobile app. That goes against the service's rules; use an account you can afford to lose. The bot only reads (search and vacancy pages) and never applies. Everything else is read from public pages and open APIs.

## Checking

There are no automated tests yet. Changes are checked with the scripts in `tools/`:

| Script | What it does |
|---|---|
| `tools/scan.py` | Runs the search and the hard filter, prints what would go to the LLM; no model calls |
| `tools/collect_sample.py` | Saves a sample of real vacancies for labelling |
| `tools/llm_eval.py` | Runs screening setups on the labelled sample, counts errors, cost and time |
| `tools/rebuild_drafts.py` | Rewrites the letters of unmarked vacancies; `--dry-run` prints them instead |
| `tools/outreach_scan.py` | Previews outreach discovery and a sample message on a throwaway database |

`jobbot.run --no-notify` runs a full pass without writing to Telegram.

## What I learned

### Where I started

The first plan was the obvious one: a Python script with Playwright that applies by itself and edits the resume on the fly when a vacancy matches by more than 80%. It fell apart on the first checks. The hh.ru job-seeker API is closed, a browser bot that applies is the riskiest thing an account can do, and a model editing a public resume could add skills I do not have. What was left was a read-only tool that does the reading for me and leaves every decision to me.

### Where I ended up

| Area | Now |
|---|---|
| Running a service | cron with jitter and `flock`, a `systemd` service, three isolated copies under separate Linux users, alerts instead of silent gaps |
| Working with an LLM | Strict JSON outputs, choosing a model by a labelled test instead of by name, a hard spend limit, prompts as config |
| Prompt safety | Treating fetched text as data: removing hidden characters, flagging injected instructions, keeping contacts out of prompts |
| Network safety | SSRF protection with DNS validation, bounded `robots.txt` parsing, rate limits, timeouts on every request |
| Product | Real users other than me: the other copies forced every field-specific word out of the code and into the config |

### What changed in how I work

- **Measure before choosing.** The model choice, the filter and the source list were all decided by checking real data: 22 labelled vacancies, a preview scan, a manual check of about 60 Telegram channels.
- **The boring path is often the right one.** Auto-apply and automatic resume edits looked like the interesting parts; both were dropped after weighing the risk against the number of vacancies.
- **Make failure loud.** A bot that stops quietly is worse than no bot, so every external failure has an alert.

## Tech stack

| Area | Tools |
|---|---|
| Language | Python 3.11+, standard library first; `requests[socks]`, `pyyaml` |
| Storage | SQLite |
| LLM | DeepSeek API (OpenAI-compatible) |
| Sources | `hh-applicant-tool` for hh.ru, public APIs and pages of job sites, Telegram channel web previews |
| Outreach search | Yandex Search API, Serper (optional) |
| Messaging | Telegram Bot API through a SOCKS5 proxy |
| Config | YAML, `.env` for secrets |
| Deploy | cron, `flock`, `systemd` |
| CI | GitHub Actions with gitleaks |

## Project structure

```
.
├── jobbot/
│   ├── run.py              # one pass of the hh.ru pipeline
│   ├── candidates.py       # shared screening step for every other source
│   ├── filters.py          # hard filter, priority, salary and office rules
│   ├── llm.py              # screening, letters, answers, prompt loading, text cleaning
│   ├── store.py            # SQLite schema and queries
│   ├── notify.py           # Telegram cards, buttons, contact placeholders
│   ├── listener.py         # buttons and commands (long polling)
│   ├── alerts.py           # failure alerts and the daily heartbeat
│   ├── stats.py            # statistics and the monthly summary
│   ├── settings.py         # .env and config.yaml loading and checks
│   ├── hh.py habr.py getmatch.py trudvsem.py tgchannels.py   # sources
│   └── outreach/           # discovery, search providers, safe fetching, targets, cards
├── prompts/example.yaml    # prompt texts for one candidate field
├── deploy/                 # cron wrappers, install_cron.sh, systemd unit
├── docs/                   # deployment guide, model choice, bot guide
├── tools/                  # preview, evaluation and rebuild scripts
├── config.example.yaml
└── .env.example
```

## What is not done

- No automated tests; checks are done with the scripts in `tools/` and by reading the output.
- Only DeepSeek is wired in; another OpenAI-compatible provider needs small changes in `llm.py`.
- Copies on the server are updated by copying files; there is no deploy script yet.
- Rejections with ❌ are stored but not yet used to tune the screening.

## License

[MIT](LICENSE)
