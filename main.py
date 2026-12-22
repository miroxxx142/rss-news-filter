import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
from html import escape, unescape
from html.parser import HTMLParser
import json
import logging
import os
from pathlib import Path
import re
import sys
import time
from typing import Any

from dotenv import load_dotenv
import feedparser
import requests

from storage import NewsStorage, compute_item_hash

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("rss-news-filter")

DEFAULT_RETRIES = 3
DEFAULT_BACKOFF_SEC = 2.0


class _HTMLStripper(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self._parts.append(data)

    def get_text(self) -> str:
        return " ".join(self._parts)


def strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    parser = _HTMLStripper()
    parser.feed(raw_html)
    parser.close()
    text = unescape(parser.get_text())
    return re.sub(r"\s+", " ", text).strip()


def truncate_words(text: str, max_len: int) -> str:
    if max_len <= 0 or len(text) <= max_len:
        return text
    chunk = text[:max_len].rstrip()
    if " " in chunk:
        chunk = chunk.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{chunk}..."


def matches_keywords(text: str, include: list[str], exclude: list[str]) -> bool:
    haystack = text.lower()
    if exclude and any(word in haystack for word in exclude):
        return False
    if include and not any(word in haystack for word in include):
        return False
    return True


@dataclass(frozen=True)
class AppConfig:
    feeds: list[str]
    include_keywords: list[str]
    exclude_keywords: list[str]
    max_summary_length: int
    request_timeout_sec: int


@dataclass
class RunStats:
    fetched: int = 0
    matched: int = 0
    skipped_dup: int = 0
    posted: int = 0
    errors: int = 0

    def summary_line(self) -> str:
        return (
            f"fetched={self.fetched} "
            f"matched={self.matched} "
            f"skipped_dup={self.skipped_dup} "
            f"posted={self.posted} "
            f"errors={self.errors}"
        )


def load_config(path: Path) -> AppConfig:
    if not path.exists():
        raise FileNotFoundError(
            f"Файл конфигурации '{path}' не найден. "
            "Скопируйте шаблон: cp config.example.json config.json"
        )

    with path.open("r", encoding="utf-8") as fh:
        raw: dict[str, Any] = json.load(fh)

    feeds = [str(url).strip() for url in raw.get("feeds", []) if str(url).strip()]
    if not feeds:
        raise ValueError("В config.json должен быть указан хотя бы один URL в поле 'feeds'.")

    include = [str(w).strip().lower() for w in raw.get("include_keywords", []) if str(w).strip()]
    exclude = [str(w).strip().lower() for w in raw.get("exclude_keywords", []) if str(w).strip()]
    max_summary_length = int(raw.get("max_summary_length", 320))
    request_timeout_sec = int(raw.get("request_timeout_sec", 15))

    return AppConfig(
        feeds=feeds,
        include_keywords=include,
        exclude_keywords=exclude,
        max_summary_length=max_summary_length,
        request_timeout_sec=request_timeout_sec,
    )


def _extract_retry_after(resp: requests.Response, fallback: float) -> float:
    header_val = resp.headers.get("Retry-After")
    if header_val and header_val.isdigit():
        return float(header_val)
    try:
        payload = resp.json()
        retry_after = payload.get("parameters", {}).get("retry_after")
        if retry_after is not None:
            return float(retry_after)
    except ValueError:
        pass
    return fallback


def fetch_feed(
    url: str,
    timeout_sec: int,
    *,
    max_retries: int = DEFAULT_RETRIES,
    backoff_sec: float = DEFAULT_BACKOFF_SEC,
) -> feedparser.FeedParserDict:
    headers = {
        "User-Agent": "rss-news-filter/1.1 (+https://github.com/miroxxx142/rss-news-filter)"
    }
    last_exc: Exception | None = None

    for attempt in range(1, max_retries + 1):
        try:
            response = requests.get(url, timeout=timeout_sec, headers=headers)
            if response.status_code == 429 or response.status_code >= 500:
                delay = _extract_retry_after(response, backoff_sec * attempt)
                if attempt < max_retries:
                    logger.warning(
                        "HTTP %d при загрузке %s (попытка %d/%d), пауза %.1f сек.",
                        response.status_code,
                        url,
                        attempt,
                        max_retries,
                        delay,
                    )
                    time.sleep(delay)
                    continue
            response.raise_for_status()
            return feedparser.parse(response.content)
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < max_retries:
                delay = backoff_sec * attempt
                logger.warning(
                    "Сетевая ошибка для %s (попытка %d/%d): %s — повтор через %.1f сек.",
                    url,
                    attempt,
                    max_retries,
                    exc,
                    delay,
                )
                time.sleep(delay)
            else:
                raise

    if last_exc:
        raise last_exc
    raise RuntimeError(f"Не удалось загрузить ленту {url}")


def format_telegram_post(title: str, summary: str, link: str) -> str:
    parts = [f"<b>{escape(title)}</b>"]
    if summary:
        parts.append(escape(summary))
    if link:
        parts.append(f'<a href="{escape(link, quote=True)}">Открыть источник</a>')
    return "\n\n".join(parts)


def send_telegram_message(
    bot_token: str,
    channel_id: str,
    html_text: str,
    *,
    timeout_sec: int = 15,
    max_retries: int = DEFAULT_RETRIES,
    backoff_sec: float = DEFAULT_BACKOFF_SEC,
) -> None:
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        "chat_id": channel_id,
        "text": html_text,
        "parse_mode": "HTML",
        "disable_web_page_preview": False,
    }

    for attempt in range(1, max_retries + 1):
        try:
            resp = requests.post(url, json=payload, timeout=timeout_sec)
        except requests.RequestException as exc:
            if attempt < max_retries:
                delay = backoff_sec * attempt
                logger.warning(
                    "Сбой сети при отправке в Telegram (попытка %d/%d): %s — пауза %.1f сек.",
                    attempt,
                    max_retries,
                    exc,
                    delay,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(f"Сетевая ошибка Telegram API: {exc}") from exc

        if resp.ok:
            return

        if resp.status_code == 429:
            delay = _extract_retry_after(resp, backoff_sec * attempt) + 0.5
            if attempt < max_retries:
                logger.warning(
                    "Telegram 429 Too Many Requests (попытка %d/%d), ждём %.1f сек.",
                    attempt,
                    max_retries,
                    delay,
                )
                time.sleep(delay)
                continue

        if resp.status_code >= 500 and attempt < max_retries:
            delay = backoff_sec * attempt
            logger.warning(
                "Telegram HTTP %d (попытка %d/%d), повтор через %.1f сек.",
                resp.status_code,
                attempt,
                max_retries,
                delay,
            )
            time.sleep(delay)
            continue

        raise RuntimeError(f"Telegram API HTTP {resp.status_code}: {resp.text[:300]}")


def process_once(
    config: AppConfig,
    storage: NewsStorage,
    *,
    dry_run: bool,
    bot_token: str,
    channel_id: str,
) -> RunStats:
    stats = RunStats()

    for feed_url in config.feeds:
        try:
            parsed = fetch_feed(feed_url, config.request_timeout_sec)
        except Exception as exc:
            stats.errors += 1
            logger.error("[ERROR] %s: %s", feed_url, exc)
            continue

        entries = getattr(parsed, "entries", [])
        if parsed.bozo and not entries:
            stats.errors += 1
            logger.error("[ERROR] Не удалось разобрать RSS %s: %s", feed_url, parsed.bozo_exception)
            continue

        stats.fetched += len(entries)
        logger.info("[OK] %s — %d записей", feed_url, len(entries))

        for entry in entries:
            title = strip_html(str(entry.get("title", ""))) or "Без заголовка"
            link = str(entry.get("link", "")).strip()
            raw_summary = str(entry.get("summary") or entry.get("description") or "")
            summary = truncate_words(strip_html(raw_summary), config.max_summary_length)

            content_hash = compute_item_hash(link, title)
            if storage.is_seen(content_hash):
                stats.skipped_dup += 1
                if dry_run:
                    print(f"[SKIP duplicate] {content_hash[:8]} | {title}")
                continue

            combined = f"{title} {summary}"
            if not matches_keywords(combined, config.include_keywords, config.exclude_keywords):
                if not dry_run:
                    storage.mark_seen(content_hash, feed_url, title, link)
                continue

            stats.matched += 1
            if dry_run:
                print(f"[MATCH] {title}")
                if summary:
                    print(f"        {summary}")
                if link:
                    print(f"        {link}")
            else:
                html_text = format_telegram_post(title, summary, link)
                try:
                    send_telegram_message(bot_token, channel_id, html_text)
                    storage.mark_seen(content_hash, feed_url, title, link)
                    stats.posted += 1
                    logger.info("[POSTED] %s", title)
                    time.sleep(1.0)
                except Exception as exc:
                    stats.errors += 1
                    logger.error("[ERROR] Не удалось отправить пост '%s': %s", title, exc)

    return stats


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Фильтр RSS-лент и автопостинг новостей в Telegram-канал."
    )
    parser.add_argument(
        "--config",
        default="config.json",
        help="Путь к JSON-конфигу (по умолчанию: config.json)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Вывести подходящие посты в консоль без отправки в Telegram и записи в БД",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Выполнить один проход и завершить работу",
    )
    parser.add_argument(
        "--test-send",
        action="store_true",
        help="Отправить тестовое сообщение в CHANNEL_ID для проверки токена и прав бота",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    bot_token = os.getenv("BOT_TOKEN", "").strip()
    channel_id = os.getenv("CHANNEL_ID", "").strip()
    db_path = os.getenv("DB_PATH", "news_state.db").strip() or "news_state.db"

    if args.test_send:
        if not bot_token or not channel_id:
            logger.error("Для --test-send задайте BOT_TOKEN и CHANNEL_ID в .env.")
            return 1
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        text = (
            "<b>rss-news-filter: тестовое сообщение</b>\n\n"
            f"Проверка подключения к каналу прошла успешно ({stamp})."
        )
        try:
            send_telegram_message(bot_token, channel_id, text)
            logger.info("Тестовое сообщение отправлено в %s.", channel_id)
            return 0
        except Exception as exc:
            logger.error("Не удалось отправить тестовое сообщение: %s", exc)
            return 1

    try:
        config = load_config(Path(args.config))
    except (FileNotFoundError, ValueError, json.JSONDecodeError) as exc:
        logger.error("%s", exc)
        return 1

    try:
        interval = int(os.getenv("CHECK_INTERVAL_SECONDS", "300"))
    except ValueError:
        logger.error("CHECK_INTERVAL_SECONDS должен быть целым числом.")
        return 1

    if not args.dry_run and (not bot_token or not channel_id):
        logger.error(
            "Для отправки в Telegram задайте BOT_TOKEN и CHANNEL_ID в .env "
            "(либо запустите с --dry-run)."
        )
        return 1

    storage = NewsStorage(db_path)

    while True:
        stats = process_once(
            config,
            storage,
            dry_run=args.dry_run,
            bot_token=bot_token,
            channel_id=channel_id,
        )
        logger.info("Итог прохода: %s", stats.summary_line())
        if args.once:
            break
        logger.info("Следующая проверка через %d сек.", interval)
        time.sleep(max(interval, 10))

    return 0


if __name__ == "__main__":
    sys.exit(main())
