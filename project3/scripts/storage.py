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
      daily_change_pct REAL, current_price TEXT, acc_trade_qty REAL, direction_code TEXT,
      snapshot_date TEXT,
      PRIMARY KEY(theme_code, stock_code)
    );
    CREATE TABLE IF NOT EXISTS theme_daily_analyses (
      theme_code TEXT NOT NULL, analysis_date TEXT NOT NULL, analysis_json TEXT NOT NULL,
      created_at TEXT NOT NULL, PRIMARY KEY(theme_code, analysis_date)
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
    member_columns = {r[1] for r in con.execute("PRAGMA table_info(members)")}
    for name, declaration in (("daily_change_pct", "REAL"), ("current_price", "TEXT"),
                              ("acc_trade_qty", "REAL"), ("direction_code", "TEXT"),
                              ("snapshot_date", "TEXT")):
        if name not in member_columns:
            con.execute(f"ALTER TABLE members ADD COLUMN {name} {declaration}")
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
            stock = str(r.get("stk_cd", "")).strip().upper() if r.get("stk_cd") else ""
            if stock.isdigit() and len(stock) <= 6:
                stock = stock.zfill(6)
            stock_name = str(r.get("stk_nm", "")).strip()
            if not code or not name:
                continue
            con.execute("INSERT INTO themes(theme_code,theme_name,updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(theme_code) DO UPDATE SET theme_name=excluded.theme_name,updated_at=excluded.updated_at",
                        (code, name, stamp))
            if stock:
                def number(value):
                    if value is None:
                        return None
                    raw = str(value).strip().replace(",", "").replace("%", "").replace("−", "-")
                    try:
                        return float(raw) if raw else None
                    except ValueError:
                        return None
                snapshot_date = r.get("snapshot_date")
                if snapshot_date is None and (r.get("flu_rt") not in (None, "") or r.get("cur_prc") not in (None, "")):
                    snapshot_date = stamp[:10]
                con.execute("""INSERT OR REPLACE INTO members
                    (theme_code,stock_code,stock_name,daily_change_pct,current_price,acc_trade_qty,direction_code,snapshot_date)
                    VALUES(?,?,?,?,?,?,?,?)""",
                    (code, stock, stock_name, number(r.get("flu_rt")),
                     str(r.get("cur_prc") or ""), number(r.get("acc_trde_qty")),
                     str(r.get("flu_sig") or ""), snapshot_date))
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
          WITH member_stats AS (
            SELECT theme_code, COUNT(DISTINCT stock_code) AS member_count,
                   AVG(daily_change_pct) AS avg_daily_change_pct
            FROM members GROUP BY theme_code
          ), article_stats AS (
            SELECT theme_code, COUNT(DISTINCT article_id) AS article_count
            FROM theme_article_links GROUP BY theme_code
          )
          SELECT t.theme_code,t.theme_name,
                 COALESCE(ms.member_count, 0) AS member_count,
                 COALESCE(a.article_count, 0) AS article_count,
                 ms.avg_daily_change_pct
          FROM themes t
          LEFT JOIN member_stats ms ON t.theme_code=ms.theme_code
          LEFT JOIN article_stats a ON t.theme_code=a.theme_code
          ORDER BY CASE WHEN ms.avg_daily_change_pct IS NULL THEN 1 ELSE 0 END,
                   ms.avg_daily_change_pct DESC, t.theme_name ASC
        """)]
        member_rows = con.execute(
            "SELECT theme_code,stock_code,stock_name,daily_change_pct,current_price,acc_trade_qty,direction_code,snapshot_date FROM members ORDER BY stock_name"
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
            "SELECT stock_code,stock_name,daily_change_pct,current_price,acc_trade_qty,direction_code,snapshot_date FROM members WHERE theme_code=? ORDER BY CASE WHEN daily_change_pct IS NULL THEN 1 ELSE 0 END, daily_change_pct DESC, stock_name ASC", (code,))]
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


def save_theme_daily_analysis(theme_code: str, analysis_date: str, payload: dict):
    con = connect()
    try:
        con.execute("""INSERT INTO theme_daily_analyses(theme_code,analysis_date,analysis_json,created_at)
            VALUES(?,?,?,?) ON CONFLICT(theme_code,analysis_date) DO UPDATE SET
            analysis_json=excluded.analysis_json,created_at=excluded.created_at""",
            (theme_code, analysis_date, json.dumps(payload, ensure_ascii=False), now()))
        con.commit()
    finally:
        con.close()


def get_theme_daily_analysis(theme_code: str, analysis_date: str):
    con = connect()
    try:
        row = con.execute("SELECT analysis_json FROM theme_daily_analyses WHERE theme_code=? AND analysis_date=?",
                          (theme_code, analysis_date)).fetchone()
        return json.loads(row["analysis_json"]) if row else None
    finally:
        con.close()


def latest_runs(limit: int = 10):
    con = connect()
    try:
        return [dict(r) for r in con.execute(
            "SELECT * FROM collection_runs ORDER BY run_id DESC LIMIT ?", (max(1, min(limit, 50)),))]
    finally:
        con.close()


def save_intelligence_analysis(theme_code, articles):
    """Persist additive intelligence fields without replacing base analysis fields."""
    con = connect()
    updated = 0
    try:
        for article in articles:
            article_id = article.get("article_id")
            if article_id is None:
                continue
            row = con.execute(
                "SELECT analysis_json FROM theme_article_links WHERE theme_code=? AND article_id=?",
                (theme_code, article_id)
            ).fetchone()
            if row is None:
                continue
            existing = json.loads(row["analysis_json"] or "{}")
            incoming = article.get("analysis") or {}
            # Merge only the intelligence-owned keys; retain the original P3 analysis.
            for key in ("intelligence_event", "related_documents", "source_document"):
                if key in incoming:
                    existing[key] = incoming[key]
            con.execute(
                "UPDATE theme_article_links SET analysis_json=? WHERE theme_code=? AND article_id=?",
                (json.dumps(existing, ensure_ascii=False), theme_code, article_id)
            )
            updated += 1
        con.commit()
        return updated
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()
