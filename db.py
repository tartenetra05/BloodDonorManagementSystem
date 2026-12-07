"""Tiny database layer: SQLite locally, PostgreSQL when DATABASE_URL is set (Render)."""
import os
import sqlite3
from flask import g

URL = os.environ.get("DATABASE_URL", "")
if URL.startswith("postgres://"):  # older style URL some hosts still hand out
    URL = "postgresql://" + URL[len("postgres://"):]
USE_PG = URL.startswith("postgresql://")
PK = "SERIAL PRIMARY KEY" if USE_PG else "INTEGER PRIMARY KEY AUTOINCREMENT"

SCHEMA = [
    f"""CREATE TABLE IF NOT EXISTS users (
        id {PK}, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'staff', created_at TEXT NOT NULL,
        consent_at TEXT, consent_version TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS donors (
        id {PK}, name TEXT NOT NULL, dob TEXT NOT NULL, gender TEXT NOT NULL,
        blood_group TEXT NOT NULL, phone TEXT NOT NULL, email TEXT, city TEXT NOT NULL,
        last_donation TEXT, notes TEXT, created_at TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id))""",
    f"""CREATE TABLE IF NOT EXISTS patients (
        id {PK}, name TEXT NOT NULL, dob TEXT NOT NULL, gender TEXT NOT NULL,
        blood_group TEXT NOT NULL, phone TEXT NOT NULL, email TEXT, hospital TEXT,
        city TEXT NOT NULL, diagnosis TEXT, created_at TEXT NOT NULL,
        user_id INTEGER REFERENCES users(id))""",
    f"""CREATE TABLE IF NOT EXISTS donations (
        id {PK}, donor_id INTEGER NOT NULL REFERENCES donors(id) ON DELETE CASCADE,
        donated_on TEXT NOT NULL, units INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS inventory (
        blood_group TEXT PRIMARY KEY, units INTEGER NOT NULL DEFAULT 0)""",
    f"""CREATE TABLE IF NOT EXISTS requests (
        id {PK}, patient_id INTEGER NOT NULL REFERENCES patients(id) ON DELETE CASCADE,
        blood_group TEXT NOT NULL, units INTEGER NOT NULL, urgency TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending', requested_on TEXT NOT NULL,
        closed_on TEXT, note TEXT)""",
    f"""CREATE TABLE IF NOT EXISTS allocations (
        id {PK}, request_id INTEGER NOT NULL REFERENCES requests(id) ON DELETE CASCADE,
        blood_group TEXT NOT NULL, units INTEGER NOT NULL)""",
]


def _connect():
    if USE_PG:
        import psycopg2
        import psycopg2.extras
        return psycopg2.connect(URL, cursor_factory=psycopg2.extras.RealDictCursor)
    conn = sqlite3.connect(os.environ.get("SQLITE_PATH", "bloodbank.db"))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def conn():
    if "db" not in g:
        g.db = _connect()
    return g.db


def _sql(sql):
    return sql.replace("?", "%s") if USE_PG else sql


def query(sql, args=()):
    cur = conn().cursor()
    cur.execute(_sql(sql), tuple(args))
    rows = [dict(r) for r in cur.fetchall()]
    cur.close()
    return rows


def one(sql, args=()):
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql, args=(), returning_id=False):
    """Run a write. Returns the new row id if returning_id, else the affected row count."""
    cur = conn().cursor()
    if returning_id and USE_PG:
        sql += " RETURNING id"
    cur.execute(_sql(sql), tuple(args))
    if returning_id:
        result = cur.fetchone()["id"] if USE_PG else cur.lastrowid
    else:
        result = cur.rowcount
    cur.close()
    return result


def rollback():
    conn().rollback()


def _close(exc):
    c = g.pop("db", None)
    if c is not None:
        if exc is not None:
            c.rollback()
        else:
            c.commit()
        c.close()


def init_app(app):
    app.teardown_appcontext(_close)


def init_db():
    from rules import BLOOD_GROUPS
    for stmt in SCHEMA:
        execute(stmt)
    for table, column, definition in [
        ("users", "consent_at", "TEXT"),
        ("users", "consent_version", "TEXT"),
        ("donors", "user_id", "INTEGER REFERENCES users(id)"),
        ("patients", "email", "TEXT"),
        ("patients", "user_id", "INTEGER REFERENCES users(id)"),
    ]:
        if USE_PG:
            exists = one(
                """SELECT 1 AS present FROM information_schema.columns
                   WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?""",
                (table, column),
            )
        else:
            exists = any(row["name"] == column for row in query(f"PRAGMA table_info({table})"))
        if not exists:
            execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    execute("CREATE UNIQUE INDEX IF NOT EXISTS donors_user_id_unique ON donors(user_id)")
    execute("CREATE UNIQUE INDEX IF NOT EXISTS patients_user_id_unique ON patients(user_id)")
    have = {r["blood_group"] for r in query("SELECT blood_group FROM inventory")}
    for grp in BLOOD_GROUPS:
        if grp not in have:
            execute("INSERT INTO inventory (blood_group, units) VALUES (?, 0)", (grp,))
