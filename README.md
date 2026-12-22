# rss-news-filter

Скрипт на Python, который опрашивает список RSS-лент, отбирает записи по ключевым и стоп-словам, отсеивает дубли через SQLite и отправляет подходящие посты в Telegram-канал.

## Как запустить

Требуется Python 3.11 или новее.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
cp .env.example .env
```

Проверить фильтрацию без отправки в Telegram:

```bash
python3 main.py --dry-run --once
```

После проверки заполните `BOT_TOKEN` и `CHANNEL_ID` в `.env` (бот должен быть добавлен администратором в канал) и запустите:

```bash
python3 main.py
```

Для одного прохода по cron используйте флаг `--once`:

```bash
python3 main.py --once
```

## Файлы

- `main.py` — загрузка RSS, очистка HTML, фильтрация по словам, отправка в Telegram и CLI-флаги (`--dry-run`, `--once`, `--config`).
- `storage.py` — нормализация ссылок, вычисление SHA-256 хэша и таблица просмотренных постов в SQLite.
- `config.example.json` — пример списка лент, `include_keywords` и `exclude_keywords`.
- `.env.example` — шаблон переменных окружения (`BOT_TOKEN`, `CHANNEL_ID`, `CHECK_INTERVAL_SECONDS`, `DB_PATH`).
- `requirements.txt` — зависимости проекта.
