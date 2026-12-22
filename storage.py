import hashlib
import sqlite3
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


def normalize_link(link: str) -> str:
    raw = link.strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    query_items = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
    ]
    clean_path = parts.path.rstrip("/")
    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            clean_path,
            urlencode(query_items),
            "",
        )
    )


def compute_item_hash(link: str, title: str) -> str:
    normalized_link = normalize_link(link)
    normalized_title = " ".join(title.lower().split())
    key = normalized_link or normalized_title
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class NewsStorage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_posts (
                    content_hash TEXT PRIMARY KEY,
                    feed_url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    link TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

    def is_seen(self, content_hash: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM seen_posts WHERE content_hash = ? LIMIT 1",
                (content_hash,),
            ).fetchone()
        return row is not None

    def mark_seen(self, content_hash: str, feed_url: str, title: str, link: str) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO seen_posts (content_hash, feed_url, title, link)
                VALUES (?, ?, ?, ?)
                """,
                (content_hash, feed_url, title, link),
            )
