from __future__ import annotations
import hashlib
import json
import sqlite3
from pathlib import Path
from datetime import datetime, timezone

BASE = Path(__file__).resolve().parents[2]
DB_PATH = BASE / "data" / "project3" / "catalyst.db"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=20)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA busy_timeout=20000")
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
    CREATE TABLE IF NOT EXISTS themes (
      theme_code TEXT PRIMARY KEY, theme_name TEXT NOT NULL, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS members (
      theme_code TEXT NOT NULL, stock_code TEXT NOT NULL, stock_name TEXT NOT NULL,
      PRIMARY KEY(theme_code, stock_code)
    );
    CREATE TABLE IF NOT EXISTS articles (
      article_id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL,
      source_type TEXT NOT NULL, title TEXT NOT NULL, description TEXT,
      url TEXT, provider_url TEXT, published_at TEXT, collected_at TEXT NOT NULL,
      raw_json TEXT, content_hash TEXT
    );
    CREATE TABLE IF NOT EXISTS theme_article_links (
      theme_code TEXT NOT NULL, article_id INTEGER NOT NULL,
      relevance TEXT, score INTEGER, analysis_json TEXT,
      PRIMARY KEY(theme_code, article_id)
    );
    CREATE TABLE IF NOT EXISTS collection_runs (
      run_id INTEGER PRIMARY KEY AUTOINCREMENT, theme_code TEXT,
      started_at TEXT NOT NULL, finished_at TEXT, status TEXT, message TEXT,
      fetched_count INTEGER DEFAULT 0
    );
    """)
    # Migrate databases created by v0.1 without deleting existing records.
    columns = {r[1] for r in con.execute("PRAGMA table_info(articles)")}
    if "content_hash" not in columns:
        con.execute("ALTER TABLE articles ADD COLUMN content_hash TEXT")
        for row in con.execute("SELECT article_id,provider,title,description,url,published_at FROM articles WHERE content_hash IS NULL"):
            raw = "|".join(str(row[k] or "") for k in ("url", "title", "description", "published_at"))
            con.execute("UPDATE articles SET content_hash=? WHERE article_id=?",
                        (hashlib.sha256(raw.encode("utf-8")).hexdigest(), row["article_id"]))
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_articles_provider_hash ON articles(provider,content_hash)")
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_articles_provider_hash ON articles(provider,content_hash)")
    con.commit()
    return con


def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def upsert_theme_data(rows):
    con = connect()
    try:
        # Replace only P3's active lookup snapshot; article history is retained.
        con.execute("DELETE FROM members")
        con.execute("DELETE FROM themes")
        stamp = now()
        for r in rows:
            code = str(r.get("thema_grp_cd", "")).strip()
            name = str(r.get("thema_nm", "")).strip()
            stock = str(r.get("stk_cd", "")).strip().zfill(6) if r.get("stk_cd") else ""
            stock_name = str(r.get("stk_nm", "")).strip()
            if not code or not name:
                continue
            con.execute("INSERT INTO themes(theme_code,theme_name,updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(theme_code) DO UPDATE SET theme_name=excluded.theme_name,updated_at=excluded.updated_at",
                        (code, name, stamp))
            if stock:
                con.execute("INSERT OR REPLACE INTO members(theme_code,stock_code,stock_name) VALUES(?,?,?)",
                            (code, stock, stock_name))
        con.commit()
        return con.execute("SELECT COUNT(*) FROM themes").fetchone()[0]
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def save_articles(theme_code, articles):
    con = connect()
    inserted = 0
    try:
        for a in articles:
            provider = str(a.get("provider") or "UNKNOWN")
            url = str(a.get("url") or "").strip()
            # Stable fallback identity for records without a usable URL.
            identity = url or "|".join(str(a.get(k) or "") for k in ("title", "description", "published_at"))
            content_hash = hashlib.sha256(identity.encode("utf-8")).hexdigest()
            cur = con.execute("""INSERT OR IGNORE INTO articles
              (provider,source_type,title,description,url,provider_url,published_at,collected_at,raw_json,content_hash)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",
              (provider, a.get("source_type", "news"), a.get("title", ""),
               a.get("description", ""), url, a.get("provider_url", ""),
               a.get("published_at"), now(), a.get("raw_json", ""), content_hash))
            inserted += max(cur.rowcount, 0)
            row = con.execute("SELECT article_id FROM articles WHERE provider=? AND content_hash=?",
                              (provider, content_hash)).fetchone()
            if row:
                analysis = a.get("analysis", {})
                con.execute("""INSERT INTO theme_article_links
                    (theme_code,article_id,relevance,score,analysis_json) VALUES(?,?,?,?,?)
                    ON CONFLICT(theme_code,article_id) DO UPDATE SET
                    relevance=excluded.relevance,score=excluded.score,analysis_json=excluded.analysis_json""",
                    (theme_code, row["article_id"], analysis.get("relevance"),
                     analysis.get("score"), json.dumps(analysis, ensure_ascii=False)))
        con.commit()
        return inserted
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def get_themes():
    con = connect()
    try:
        themes = [dict(r) for r in con.execute("""
          SELECT t.theme_code,t.theme_name,COUNT(DISTINCT m.stock_code) member_count,
                 COUNT(DISTINCT l.article_id) article_count
          FROM themes t LEFT JOIN members m ON t.theme_code=m.theme_code
          LEFT JOIN theme_article_links l ON t.theme_code=l.theme_code
          GROUP BY t.theme_code ORDER BY t.theme_name
        """)]
        member_rows = con.execute(
            "SELECT theme_code,stock_code,stock_name FROM members ORDER BY stock_name"
        ).fetchall()
        by_theme = {}
        for row in member_rows:
            by_theme.setdefault(row["theme_code"], []).append({
                "stock_code": row["stock_code"], "stock_name": row["stock_name"]
            })
        for theme in themes:
            theme["members"] = by_theme.get(theme["theme_code"], [])
        return themes
    finally:
        con.close()


def get_theme_detail(code):
    con = connect()
    try:
        theme = con.execute("SELECT * FROM themes WHERE theme_code=?", (code,)).fetchone()
        members = [dict(r) for r in con.execute(
            "SELECT stock_code,stock_name FROM members WHERE theme_code=? ORDER BY stock_name", (code,))]
        articles = []
        for r in con.execute("""SELECT a.*,l.relevance,l.score,l.analysis_json
          FROM theme_article_links l JOIN articles a ON a.article_id=l.article_id
          WHERE l.theme_code=? ORDER BY COALESCE(a.published_at,'') DESC,a.article_id DESC""", (code,)):
            item = dict(r)
            item["analysis"] = json.loads(item.pop("analysis_json") or "{}")
            articles.append(item)
        return (dict(theme) if theme else None), members, articles
    finally:
        con.close()


def latest_runs(limit: int = 10):
    con = connect()
    try:
        return [dict(r) for r in con.execute(
            "SELECT * FROM collection_runs ORDER BY run_id DESC LIMIT ?", (max(1, min(limit, 50)),))]
    finally:
        con.close()
