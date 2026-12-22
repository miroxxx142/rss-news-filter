# rss-news-filter

Скрипт на Python, который опрашивает список RSS-лент, отбирает записи по ключевым и стоп-словам, отсеивает дубли по SHA-256 в SQLite и отправляет подходящие посты в Telegram-канал.

## Возможности

- Дедупликация по SHA-256 нормализованной ссылки (без `utm_*` и завершающего `/`) в SQLite.
- Фильтрация по `include_keywords` и `exclude_keywords`, очистка HTML-тегов и обрезка текста по границе слова.
- Повторные попытки (retry с паузой) при сбоях сети, `5xx` и `429 Too Many Requests` (с учётом `retry_after`).
- Изоляция ошибок по лентам и сводная статистика в конце каждого прохода (`fetched / matched / skipped_dup / posted / errors`).
- Режимы `--dry-run`, `--once` и `--test-send`.

## Запуск

Требуется Python 3.11+.

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp config.example.json config.json
cp .env.example .env
```

Проверить фильтрацию без отправки в Telegram:

```bash
python3 main.py --dry-run --once
```

Проверить токен и права бота в канале (заполните `BOT_TOKEN` и `CHANNEL_ID` в `.env`):

```bash
python3 main.py --test-send
```

Запустить в рабочем режиме (цикл с интервалом `CHECK_INTERVAL_SECONDS`) или разово под cron:

```bash
python3 main.py
python3 main.py --once
```

## Пример вывода `--dry-run`

```text
2026-12-22 14:00:01 INFO [OK] https://habr.com/ru/rss/articles/?fl=ru — 20 записей
[SKIP duplicate] 9f3a1c8e | Как настроить SQLite для небольших сервисов
[MATCH] Обзор новых возможностей Python 3.13
        Разбираем изменения в стандартной библиотеке, улучшения asyncio и типизации...
        https://habr.com/ru/articles/example/
2026-12-22 14:00:02 INFO [OK] https://www.python.org/blogs/rss/ — 5 записей
2026-12-22 14:00:02 INFO Итог прохода: fetched=25 matched=1 skipped_dup=1 posted=0 errors=0
```

## Файлы

- `main.py` — загрузка лент с retry, фильтрация, отправка в Telegram, статистика и CLI.
- `storage.py` — нормализация ссылок, SHA-256 хэши и таблица просмотренных постов в SQLite.
- `config.example.json` — пример списка лент, `include_keywords` и `exclude_keywords`.
- `.env.example` — шаблон переменных окружения (`BOT_TOKEN`, `CHANNEL_ID`, `CHECK_INTERVAL_SECONDS`, `DB_PATH`).
- `requirements.txt` — зависимости проекта.
