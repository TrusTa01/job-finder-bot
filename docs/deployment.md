# Deployment guide

How to run your own copy of the bot on a VPS. It takes about an hour, most of it spent on writing the candidate profile and the search config. Nothing here sends applications: the bot only finds vacancies and posts a report with a draft letter to your Telegram.

## What you need

| Item | Notes |
|---|---|
| A VPS in your own country | Ubuntu 22.04/24.04, 1 vCPU, 1-2 GB RAM, about 3-5 USD a month. hh.ru must be reachable from its IP. |
| A computer for the one-time hh.ru login | Windows, macOS or Linux with Python 3.11+. The login needs a browser or phone and may show a captcha. |
| An hh.ru account | With at least one published resume. |
| A DeepSeek API key | platform.deepseek.com, top up a few dollars. Expect well under 1 USD a month. Other OpenAI-compatible providers need small changes in `jobbot/llm.py`. |
| A Telegram bot | Create it with @BotFather and keep the token. |
| A SOCKS5 proxy outside your country | Only if `api.telegram.org` is blocked from your VPS (it is from Russian IPs). It is used for Telegram traffic only, never for hh.ru. |

**Risk you accept.** hh.ru closed its job-seeker API on 15 December 2025. The bot reads vacancies through `hh-applicant-tool`, which pretends to be the official mobile app. That goes against the service's rules and the account can be blocked. The bot only reads (search and vacancy pages) and never applies, which keeps the footprint small, but the risk is not zero. Use an account you can afford to lose.

## 1. Prepare the VPS

Log in as root and create an unprivileged user, then work as that user:

```bash
adduser bot
mkdir -p /home/bot/.ssh && cp ~/.ssh/authorized_keys /home/bot/.ssh/
chown -R bot:bot /home/bot/.ssh
apt update && apt install -y python3-venv git
```

Use SSH keys and turn off password login in `/etc/ssh/sshd_config` (`PasswordAuthentication no`). Do not give the bot user sudo.

## 2. Get the code

```bash
su - bot
git clone <your fork or copy of the repository> job-autofinder
cd job-autofinder
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## 3. Log in to hh.ru (on your own computer)

Do this on your computer, not on the VPS, so the login comes from your usual IP and you can solve a captcha:

```bash
pip install hh-applicant-tool
hh-applicant-tool authorize
```

Follow the prompts. The session is stored in `~/.config/hh-applicant-tool` (on Windows `%USERPROFILE%\.config\hh-applicant-tool`). Copy that whole folder to the same path of the `bot` user on the VPS:

```bash
scp -r ~/.config/hh-applicant-tool bot@YOUR_VPS:~/.config/
```

Check that it works on the VPS:

```bash
.venv/bin/hh-applicant-tool -c ~/.config/hh-applicant-tool call-api /me
```

You should get JSON with your account data. The token expires about every two weeks; the bot then sends a Telegram alert and you repeat this step.

## 4. Secrets: `.env`

```bash
cp .env.example .env
chmod 600 .env
nano .env
```

- `DEEPSEEK_API_KEY`: your key. Leave `OPENROUTER_API_KEY` and `LLM_PROXY_URL` empty (DeepSeek is reachable directly from Russia; set `LLM_PROXY_URL` only if it is blocked for you).
- `TELEGRAM_BOT_TOKEN`: the token from @BotFather.
- `TELEGRAM_CHAT_ID`: your chat id. Send any message to your bot, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` (through the proxy if needed) and read `message.chat.id`.
- `TELEGRAM_PROXY_URL`: `socks5://user:pass@host:port` if Telegram is blocked. The bot converts it to `socks5h` so DNS goes through the proxy too.

Never commit `.env`. It is in `.gitignore`.

## 5. Your search config and profile

```bash
cp config.example.yaml config.yaml
mkdir -p data && nano data/profile.txt
```

**`config.yaml`** defines what to look for. The main parts:
- `search.queries`: hh.ru searches. `field: name` searches titles, `field: all` searches the full text.
- `work_formats: [REMOTE]`: add `HYBRID` or `ON_SITE` if you accept them.
- `prompts`, `availability_msk`, `habr_queries`, `secondary_terms`, `stack_labels`, `form_labels`: the candidate's field. Choose a prompt file from `prompts/` and set the words for Habr and GetMatch.
- `candidate_gender`: `male` or `female`. It sets the verb forms in the bot's button (Откликнулся / Откликнулась) and in the drafted letters. Not detected automatically: set it once when you install a copy.
- `telegram_channels`: the public Telegram job channels to watch (names without `@`). **This list is not filled in automatically: write the channels for your field by hand.** Without it, or with an empty list, no channels are read. The same list appears in the bot's user guide.
- `form_answers`: your ready answers for questionnaires (salary, city, experience). Phone and Telegram nick go to `.env` (`APPLY_PHONE`, `APPLY_TELEGRAM`).
- `title_signals` and `description_signals`: words that make a vacancy relevant. Generic titles such as "Mobile developer" are kept only when the description contains a description signal.
- `seniority`, `stop_roles_keywords`, `stop_text_keywords`: what to skip.
- `limits.daily_llm_budget_usd`: the bot stops using the LLM and alerts when the last 24 hours cost this much.

Run `python -m tools.scan` on your computer to preview what the filter lets through before you start spending on the LLM.

**`data/profile.txt`** is a plain-text description of you that goes into every prompt: stack, real experience, what you have not done, availability. This is the most important file. The letter writer is told to use only facts from it, so anything not written there will not appear in letters, and anything false written there will. Include an explicit "I have not worked with ..." list; the bot uses it to write honest one-sentence gaps instead of inventing skills.

Also edit the prompts in `jobbot/llm.py` (`SCREEN_SYSTEM`, `LETTER_SYSTEM`) and the time zone sentence if you are in another time zone. They are written for one specific candidate and stack.

## 6. First run

```bash
.venv/bin/python -m jobbot.run --no-notify --limit 3
```

This stores results without writing to Telegram. Read the output: `found` is how many vacancies matched your queries, `new` how many were unseen, `ready` how many passed screening. Then run without `--no-notify` once to see a real message in Telegram.

The first real run finds the whole 30-day backlog. The `--limit` flag caps how many vacancies are sent to the LLM per pass, so the backlog is processed over several passes instead of in one burst.

## 7. Schedule it

```bash
crontab -e
```

```
*/15 * * * * /home/bot/job-autofinder/deploy/run_pass.sh
```

`deploy/run_pass.sh` runs every pass during the day (06:00-21:59 Moscow time) and only the first pass of each hour at night, adds a random delay of up to two minutes, and takes a lock so passes never overlap. Change the hours inside the script if your day differs. To run every pass day and night in one copy, create an empty file `data/around_the_clock` there (`touch data/around_the_clock`); it also lifts the night pause of `run_outreach.sh`, which otherwise runs only 06:00-21:59. Output goes to `data/run.log`.

### Direct outreach ("hidden market"), optional

A separate pass with its own cron line, lock and log, so it never slows the vacancy pass:

```
7 * * * * /home/bot/job-autofinder/deploy/run_outreach.sh
```

1. `chmod +x deploy/run_outreach.sh`. Add the `outreach:` block to `config.yaml` (see `config.example.yaml`): at least `profile_terms`, the words that describe what you do.
2. For its own search, create a service account in Yandex Cloud with the role `search-api.webSearch.user`, make an API key, and put it in `.env` as `YANDEX_SEARCH_API_KEY` (an optional `SERPER_API_KEY` adds Google results through serper.dev: with `outreach.discovery.combine: true`, the default, every search provider that has a key is asked and the results are merged, so the pool is wider; if one is down the other carries on). DuckDuckGo needs no key but answers servers with a bot check, so it is not a real fallback. Without any key the bot still works on the seed pages and Habr queries from `config.yaml`, but finds nothing by itself.
3. Preview before switching on: `python -m tools.outreach_scan` runs the search, classifies a few pages and drafts a sample message, using a throwaway database and sending nothing.
4. Switch on in the chat with `/hidden on` (off: `/hidden off`). Restart the listener after copying the code (`systemctl restart jobbot-listener`): it is a long-running service and learns the new buttons and commands only on start.

It writes only to `data/outreach.log`. Costs: the search (Yandex bills per request, so `outreach.discovery.max_queries_per_day` is 30 by default; check the first days' charges in the Yandex Cloud billing page. The cheaper deferred mode, `yandex_mode: async`, answered "unknown service" for the author's account, hence sync is the default) and a few cents of DeepSeek per day, counted in the same `daily_llm_budget_usd`.

### Freelance orders (Kwork), optional

A third section for work on exchanges instead of a job: the bot reads new orders, screens them against a separate profile and sends a card with a price range and a draft bid. It never writes to an exchange: Kwork's order list is public and needs no login, and you answer the customer by hand. Own cron line, lock and log:

```
*/5 * * * * /home/bot/job-autofinder/deploy/run_freelance.sh
```

1. `chmod +x deploy/run_freelance.sh`. Install the line with `bash deploy/install_cron.sh <linux-user> freelance` (without the second word the script leaves the freelance line alone).
2. Write `data/freelance_profile.txt`: what you sell, rates, cases, what not to say (see `docs/freelance_profile.example.txt`). It is separate from `data/profile.txt`, which is written for a job search.
3. Optional `freelance:` block in `config.yaml` (see `config.example.yaml`): categories, minimum budget, rates.
4. Preview: `python -m tools.freelance_scan` lists what the exchange returns and what the filter drops, sending nothing; `--llm 3` also screens three orders and writes bids (costs a few cents).
5. Switch on in the chat with `/freelance_on`. Restart the listener after copying the code.

Customers' files (optional). Kwork lets a file be downloaded only when logged in, so the bot needs the session of a **separate bot account** (not your main one): log in to Kwork in a browser **through the proxy the server will use** (`PROXY_URL=socks5://user:pass@host:port` in `.env`), because the session is tied to the address and browser; put the request's `Cookie` header into `.env` as `KWORK_COOKIE=...` and its `User-Agent` header as `KWORK_USER_AGENT=...` (renew it when the bot reports that the login stopped working). Files are downloaded only for orders that passed the filter, at most 8 per order, from kwork.ru: documents and texts up to 5 MB (docx, pdf, xlsx, pptx, odt, ods, odp, txt, md, csv, html, json, svg, xml, yaml), pictures up to 20 MB (png, jpg, webp, gif, read by the model), video and sound up to 100 MB (mp4, mov, webm, mkv, avi, mp3, m4a, ogg, wav and the like: frames go to the model, the first 20 minutes of sound to DeepSeek speech recognition). Programs, archives and old doc/xls are not opened. Each is scanned with ClamAV first; a file that is infected or could not be scanned is never read. Then its text goes to the model as customer data. Setup on the server: `apt install clamav` (no daemon), `apt install --no-install-recommends ffmpeg` for video and sound, `pip install pypdf` in the venv for pdf. If the server's IP is blocked by the ClamAV CDN (freshclam answers 403), disable `clamav-freshclam` and update through a SOCKS5 proxy: put `PROXY_URL=socks5://user:pass@host:port` into `.env`, `apt install proxychains4`, write `/etc/clamav/proxychains.conf` (root:clamav, mode 640) and run `freshclam` as the clamav user under `proxychains4 -q -f /etc/clamav/proxychains.conf` from a cron line (`/etc/cron.d/clamav-update`, every 4 hours; the CDN allows one request an hour). A leftover `freshclam.dat` from a blocked attempt keeps freshclam from trying again: move it aside. Without a proxy, `bash tools/push_clamav_db.sh` run on another computer every few days does the same. One scan takes about 17 seconds and 1 GB of memory.

The pass runs around the clock: on an exchange the first bids win. It writes only to `data/freelance.log`. To add an exchange, write one adapter in `jobbot/freelance/adapters/` that returns `Order` objects and list it in `adapters()`; the filter, screening, cards and switches are shared. Unit tests (parser, filter, price formula): `python -m unittest discover -s tests -t .`.

## 8. The ✕ button (optional, recommended)

Every message carries a ✕ button that deletes it. A small service listens for button presses (long polling, about 30 MB of memory). Install it as root, after editing `User=` and the two paths in `deploy/jobbot-listener.service` for your Linux user:

```bash
cp deploy/jobbot-listener.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now jobbot-listener
systemctl status jobbot-listener
```

The same service answers questionnaires: reply to a vacancy card with the employer's questions and the bot replies with drafted answers. Set `form_answers` in `config.yaml` and `APPLY_PHONE`, `APPLY_TELEGRAM` in `.env` first (see the examples). On its first start the listener sends the user guide `docs/bot-help.txt` to the chat once (and registers the `/help` command); its "where the bot searches" part is generated from `search.queries` and `telegram_channels` in `config.yaml`, so only the rest of the text, if at all, needs editing for the person who will use this copy. Only presses and replies from the chat in `TELEGRAM_CHAT_ID` are honoured. Telegram refuses to delete messages older than 48 hours; for those the text is replaced by "✕ убрано". One bot token can be read by only one process (`getUpdates`), so every copy of the bot needs its own Telegram bot and its own listener service (`jobbot-listener2` and so on).

## Running a second copy on the same server

One small VPS can host several independent copies, for example for two people. Each copy has its own Linux user, so sessions, keys, databases and cron jobs never mix.

| | First copy | Second copy |
|---|---|---|
| Linux user | `bot` | `bot2` |
| Code and data | `/home/bot/job-autofinder` | `/home/bot2/job-autofinder` |
| hh.ru session | `/home/bot/.config/hh-applicant-tool` | `/home/bot2/.config/hh-applicant-tool` |
| `.env`, `config.yaml`, `data/profile.txt` | its own | its own |
| Telegram | its own bot and chat id | its own bot (recommended) or the same bot with another chat id |
| cron | its own line | its own line |

Steps: repeat sections 1-7 for the new user (create `bot2` in section 1, copy the code into its home, run the hh.ru login on the second person's own computer and copy the session to `bot2`, fill in a separate `.env`, `config.yaml` and `profile.txt`, add its own cron line). The lock file lives inside each project folder (`data/run.lock`), so the copies do not block each other, and the random start delay spreads their passes.

Shared safely: the Telegram proxy, the server, the code. For the LLM, either use one DeepSeek key or create a second key on the same account and give each copy its own `daily_llm_budget_usd`, so the costs stay separate. Code updates must be copied to each copy.

Things to know:
- **The profile must be written from the second person's real skills and approved by them.** The letter writer uses only what is in `profile.txt`; invented facts end up in letters sent under their name.
- **The prompts in `jobbot/llm.py` are written for one profession and stack.** For another field, rewrite `SCREEN_SYSTEM` and `LETTER_SYSTEM` and the queries in `config.yaml`.
- **Both hh.ru accounts read from the same server IP.** That is a small extra signal for hh.ru. The bot only reads and makes a few dozen requests per pass, so the risk is low, but if it matters, put the second copy on its own server.
- **Each person accepts the risk for their own hh.ru account** (see the risk note at the top).

## What you will receive

- A message per suitable hh.ru vacancy: title, company, link, verdict, and a draft cover letter.
- Vacancies from Habr Career and GetMatch, screened by the LLM, each with a draft cover letter.
- Posts from the public Telegram channels listed in `jobbot/tgchannels.py` (edit `CHANNELS` there to follow others), screened the same way, with a draft personal message to the post's author. Prompt: `DM_SYSTEM` in `jobbot/llm.py`.
- Alerts: hh.ru unreachable or session expired, vacancy descriptions not loading, model failing, daily budget hit, crash. The same problem is reported at most every six hours.
- One heartbeat message a day after 09:00 Moscow time with the previous day's numbers.

## Maintenance

| Task | How |
|---|---|
| Renew the hh.ru session (about every 2 weeks) | Repeat step 3 when the alert arrives. |
| Update the code | Pull or copy the changed files to the VPS, no restart needed (cron starts a new process each time). |
| See what happened | `tail -50 data/run.log` |
| Check spending | The last line of a pass prints the total LLM spend in USD. |
| Reset state | Stop cron, delete `data/jobs.sqlite`; the next run treats everything as new. |
| Stop the bot | Remove the cron line. |

## Troubleshooting

- **"hh.ru не вернул ни одной вакансии"**: the session expired or hh.ru blocked the IP. Repeat step 3; if it still fails, test `call-api /me` by hand.
- **No Telegram messages but passes succeed**: check the proxy and chat id; failed sends are retried on the next pass, so look at `data/run.log` for `telegram send failed`.
- **Every letter sounds like someone else**: the prompts in `jobbot/llm.py` and `data/profile.txt` are still written for the original author.
- **Many irrelevant vacancies**: tighten `description_signals` and `stop_roles_keywords`, then rerun `python -m tools.scan`.
- **Costs higher than expected**: lower `--limit` in `run_pass.sh` or `daily_llm_budget_usd` in `config.yaml`.
