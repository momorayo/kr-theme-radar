
from __future__ import annotations
import sqlite3, json
from pathlib import Path
from datetime import datetime, timezone

DB_PATH = Path("data/project3/catalyst.db")

def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS themes (
      theme_code TEXT PRIMARY KEY, theme_name TEXT NOT NULL, updated_at TEXT
    );
    CREATE TABLE IF NOT EXISTS members (
      theme_code TEXT NOT NULL, stock_code TEXT NOT NULL, stock_name TEXT NOT NULL,
      PRIMARY KEY(theme_code, stock_code)
    );
    CREATE TABLE IF NOT EXISTS articles (
      article_id INTEGER PRIMARY KEY AUTOINCREMENT,
      provider TEXT NOT NULL, source_type TEXT NOT NULL, title TEXT NOT NULL,
      description TEXT, url TEXT, provider_url TEXT, published_at TEXT,
      collected_at TEXT NOT NULL, raw_json TEXT,
      UNIQUE(provider, url)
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
    con.commit()
    return con

def now():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def upsert_theme_data(rows):
    con = connect()
    try:
        # Replace only P3's active lookup snapshot. P1's timestamped raw archives remain untouched.
        con.execute("DELETE FROM members")
        con.execute("DELETE FROM themes")
        for r in rows:
            code = str(r.get("thema_grp_cd", "")).strip()
            name = str(r.get("thema_nm", "")).strip()
            stock = str(r.get("stk_cd", "")).strip()
            stock_name = str(r.get("stk_nm", "")).strip()
            if not code or not name:
                continue
            con.execute("INSERT INTO themes(theme_code,theme_name,updated_at) VALUES(?,?,?) "
                        "ON CONFLICT(theme_code) DO UPDATE SET theme_name=excluded.theme_name,updated_at=excluded.updated_at",
                        (code, name, now()))
            if stock:
                con.execute("INSERT OR REPLACE INTO members(theme_code,stock_code,stock_name) VALUES(?,?,?)",
                            (code, stock, stock_name))
        con.commit()
    finally:
        con.close()

def save_articles(theme_code, articles):
    con = connect()
    inserted = 0
    try:
        for a in articles:
            cur = con.execute("""INSERT OR IGNORE INTO articles
              (provider,source_type,title,description,url,provider_url,published_at,collected_at,raw_json)
              VALUES(?,?,?,?,?,?,?,?,?)""",
              (a.get("provider",""), a.get("source_type","news"), a.get("title",""),
               a.get("description",""), a.get("url",""), a.get("provider_url",""),
               a.get("published_at"), now(), a.get("raw_json","")))
            if cur.rowcount:
                inserted += 1
            row = con.execute("SELECT article_id FROM articles WHERE provider=? AND url=?",
                              (a.get("provider",""), a.get("url",""))).fetchone()
            if row:
                analysis = a.get("analysis", {})
                con.execute("""INSERT OR REPLACE INTO theme_article_links
                    (theme_code,article_id,relevance,score,analysis_json) VALUES(?,?,?,?,?)""",
                    (theme_code, row["article_id"], analysis.get("relevance"),
                     analysis.get("score"), json.dumps(analysis, ensure_ascii=False)))
        con.commit()
        return inserted
    finally:
        con.close()

def get_themes():
    con = connect()
    try:
        return [dict(r) for r in con.execute("""
          SELECT t.theme_code,t.theme_name,COUNT(DISTINCT m.stock_code) member_count,
                 COUNT(DISTINCT l.article_id) article_count
          FROM themes t LEFT JOIN members m ON t.theme_code=m.theme_code
          LEFT JOIN theme_article_links l ON t.theme_code=l.theme_code
          GROUP BY t.theme_code ORDER BY t.theme_name
        """)]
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
