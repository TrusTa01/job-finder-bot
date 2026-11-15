# job-autofinder: контекст для Claude

Личный помощник по поиску работы. Бот смотрит несколько источников вакансий, каждую проверяет через LLM, пишет черновик письма и шлёт карточку в Telegram. Отклик человек отправляет вручную, автоотклик сознательно не делается.

Подробности: [README.ru.md](../README.ru.md), [docs/deployment.md](../docs/deployment.md), [docs/model-choice.md](../docs/model-choice.md), [docs/bot-help.txt](../docs/bot-help.txt) (инструкция для пользователя бота).

## Две копии бота на одном сервере

Один VPS (ssh-хосты `ja-root` и `ja-bot` в `~/.ssh/config`, IP 161.104.35.64) держит две независимые копии. У каждой свой Linux-пользователь, база, сессия hh.ru, Telegram-бот и cron.

| | Копия 1 | Копия 2 |
|---|---|---|
| Для кого | Flutter/Dart-разработчик | маркетинг, реклама, SMM, дизайн (девушка, без опыта работы) |
| Пользователь | `bot` | `bot2` |
| Папка | `/home/bot/job-autofinder` | `/home/bot2/job-autofinder` |
| Промпты | `prompts/flutter.yaml` | `prompts/marketing.yaml` |
| Профиль кандидата | `data/profile.txt` | `data/profile.txt` |
| Слушатель кнопок | `jobbot-listener.service` | `jobbot-listener2.service` |
| Время на связи (МСК) | 07:00-16:00 | 07:00-14:00 |

Общее: часовой пояс Владивосток (UTC+10), cron `*/15 * * * *` на `deploy/run_pass.sh` и `7 * * * *` на `deploy/run_outreach.sh`.

## Где что лежит

В репозитории (git, ветка `main`, коммиты в стиле Conventional Commits):

- `jobbot/` - код: `run.py` (проход), `hh.py`, `habr.py`, `getmatch.py`, `trudvsem.py`, `tgchannels.py` (источники), `filters.py` (жёсткий фильтр до LLM), `llm.py` (запросы к модели), `notify.py` (Telegram), `listener.py` (кнопки и ответы на анкеты), `store.py` (SQLite), `alerts.py`, `stats.py`, `candidates.py`, `settings.py`.
- `jobbot/outreach/` - поиск «скрытого рынка»: каталоги, веб, цели для личных писем.
- `prompts/*.yaml` - тексты промптов (`screen`, `letter`, `dm`, `answer`). В git только `example.yaml`; рабочие `flutter.yaml` и `marketing.yaml` лежат лишь на сервере.
- `deploy/` - `run_pass.sh`, `run_outreach.sh`, `install_cron.sh`, `jobbot-listener.service`.
- `tools/` - ручные утилиты: `scan.py`, `llm_eval.py`, `collect_sample.py`, `rebuild_drafts.py`, `outreach_scan.py`.
- `config.example.yaml`, `.env.example` - образцы настроек.

Только на сервере, в git не попадает (`.gitignore`):

- `config.yaml` - настройки копии: запросы поиска, `prompts`, `availability_msk`, `location_note`, `description_signals`, `form_answers`, бюджет LLM.
- `.env` - секреты (токены, ключ DeepSeek, контакты). Не читать и не выводить.
- `data/profile.txt` - описание кандидата. **Самый важный файл**: письма и ответы строятся только из фактов отсюда. Чего нет в профиле, бот считает «не умеет» и пишет «готов освоить».
- `data/jobs.sqlite` (состояние), `data/descriptions.json`, `data/sources.json` (включённые источники), `data/run.log`, `data/outreach.log`, `data/run.lock`.
- `.venv/` - окружение Python.

На сервере папки НЕ git-репозитории: код копируют вручную в каждую копию, при обновлении правку надо перенести в обе (`bot` и `bot2`). Cron запускает новый процесс каждый раз, перезапуск не нужен; для `listener.py` нужен `systemctl restart jobbot-listener` или `jobbot-listener2`.

## Как менять данные кандидата

1. Навыки, проекты, образование, чего не умеет: `data/profile.txt` нужной копии. Перед правкой сделать копию `profile.txt.bak-ГГГГММДД` рядом.
2. Правила тона, критерии «подходит / не подходит»: `prompts/<имя>.yaml`.
3. Поиск, города, источники, часы, бюджет: `config.yaml`.
4. Профиль пишется из реальных навыков человека и утверждается им. Ничего не выдумывать, формулировки «коммерческий опыт» для копии 2 запрещены.

## Правила работы

- Логи читать только на чтение (`tail data/run.log`, `journalctl -u jobbot-listener2`). Профили ssh-mcp `<имя>-ro` для чтения, без подтверждений; если ssh-mcp недоступен в сессии, чтение по ssh-хосту допустимо, запись только по явной просьбе.
- Любая запись на сервер (профиль, config, код, cron, сервис) делается с бэкапом файла и только по явной просьбе пользователя. Предпочтительно через код инфраструктуры, а не руками.
- Не трогать сеть и прокси, на которых держится сессия пользователя.
- В коде и текстах не использовать длинное и среднее тире (— и –): только дефис и запятые (требование к письмам бота).
- Секреты (`.env`, токены, ключи) не читать, не копировать, не коммитить.
- Коммиты без `Co-Authored-By`, если пользователь не просил.

## Чего ещё нет в репозитории

Рабочие `prompts/flutter.yaml` и `prompts/marketing.yaml`, `config.yaml` и профили существуют только на сервере. Копию в репозитории стоит заводить только по просьбе и без секретов.
