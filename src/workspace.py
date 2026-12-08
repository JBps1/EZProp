import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path

from pipeline import DATA

COOKIE = "ezprop_session"
SESSION_SECONDS = 12 * 60 * 60
LOCAL_OWNER = "local"
PROJECT_ID = re.compile(r"[a-f0-9]{64}")


def local_mode():
    return os.getenv("EZPROP_LOCAL") == "1"


def storage():
    return Path(os.getenv("EZPROP_STORAGE", str(DATA.parent / "private"))).resolve()


def project_root(owner):
    if owner == LOCAL_OWNER:
        return DATA
    if not re.fullmatch(r"[a-f0-9]{32}", owner):
        raise ValueError("Invalid account")
    return storage() / "accounts" / owner / "projects"


@lru_cache
def database_path(root):
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = root / "workspace.sqlite3"
    with database_connection(path) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS accounts (
                id TEXT PRIMARY KEY, username TEXT NOT NULL UNIQUE,
                salt BLOB NOT NULL, password BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY, owner TEXT NOT NULL, expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS login_attempts (
                ip TEXT PRIMARY KEY, count INTEGER NOT NULL, expires REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
                payload TEXT NOT NULL, project TEXT, label TEXT NOT NULL,
                state TEXT NOT NULL, message TEXT NOT NULL, created REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS jobs_by_owner ON jobs(owner, created);
            CREATE INDEX IF NOT EXISTS pending_jobs ON jobs(state, created);
            CREATE TABLE IF NOT EXISTS job_timing (
                job_id TEXT PRIMARY KEY, started REAL NOT NULL,
                duration REAL, finished REAL, render_started REAL, rendered_at REAL,
                rendered INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS job_stage_timing (
                job_id TEXT NOT NULL, stage TEXT NOT NULL, seconds REAL NOT NULL,
                PRIMARY KEY (job_id, stage)
            );
        """)
    return path


@contextmanager
def database_connection(path):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def database():
    return database_connection(database_path(storage()))


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024**2)


def create_account(username, password):
    username = username.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9._@+-]{1,127}", username):
        raise ValueError("Enter a username with 2–128 letters, numbers or username characters.")
    if len(password) < 15 or len(password) > 128:
        raise ValueError("Use a password between 15 and 128 characters.")
    owner = secrets.token_hex(16)
    salt = secrets.token_bytes(16)
    digest = password_hash(password, salt)
    try:
        with database() as db:
            db.execute("INSERT INTO accounts VALUES (?, ?, ?, ?)", (owner, username, salt, digest))
    except sqlite3.IntegrityError as error:
        raise ValueError("That username already exists.") from error
    return owner


def sign_in(username, password, ip):
    now = time.time()
    username = username.strip().casefold()
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM login_attempts WHERE expires <= ?", (now,))
        attempts = db.execute("SELECT count FROM login_attempts WHERE ip = ?", (ip,)).fetchone()
        if attempts and attempts["count"] >= 8:
            return None
        db.execute("""
            INSERT INTO login_attempts VALUES (?, 1, ?)
            ON CONFLICT(ip) DO UPDATE SET count = count + 1
        """, (ip, now + 300))
        account = db.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    if len(password) > 128:
        return None
    digest = password_hash(password, account["salt"] if account else bytes(16))
    if not account or not hmac.compare_digest(digest, account["password"]):
        return None
    token = secrets.token_urlsafe(32)
    with database() as db:
        db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
        db.execute("DELETE FROM login_attempts WHERE ip = ?", (ip,))
        db.execute("INSERT INTO sessions VALUES (?, ?, ?)",
                   (token_hash(token), account["id"], now + SESSION_SECONDS))
    return token


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_owner(token):
    if not token or not re.fullmatch(r"[a-zA-Z0-9_-]{43}", token):
        return None
    with database() as db:
        row = db.execute("SELECT owner FROM sessions WHERE token = ? AND expires > ?",
                         (token_hash(token), time.time())).fetchone()
    return row["owner"] if row else None


def sign_out(token):
    if token:
        with database() as db:
            db.execute("DELETE FROM sessions WHERE token = ?", (token_hash(token),))
