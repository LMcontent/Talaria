"""Shared schema, including when the workbench is used first."""
import os
import sqlite3
from pathlib import Path


def workspace():
    return Path(os.getenv('WORKSPACE_DIR', './workspace')).resolve()


def db(root=None):
    DB_PATH = (root if root is not None else workspace()) / "research.sqlite3"
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c=sqlite3.connect(str(DB_PATH), timeout=20); c.row_factory=sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL'); c.execute('PRAGMA foreign_keys=ON')
    c.executescript('''
    CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, session_key TEXT UNIQUE NOT NULL, goal TEXT NOT NULL, criteria_json TEXT NOT NULL DEFAULT '[]', status TEXT NOT NULL DEFAULT 'active', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS candidates(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, name TEXT NOT NULL, manufacturer TEXT DEFAULT '', model TEXT DEFAULT '', variant TEXT DEFAULT '', part_number TEXT DEFAULT '', status TEXT NOT NULL DEFAULT 'new', UNIQUE(session_id,name));
    CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, source_type TEXT DEFAULT '', quality REAL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS observations(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER NOT NULL REFERENCES candidates(id) ON DELETE CASCADE, attribute TEXT NOT NULL, value TEXT NOT NULL, unit TEXT DEFAULT '', currency TEXT DEFAULT '', conditions TEXT DEFAULT '', confidence TEXT NOT NULL DEFAULT 'medium', source_id INTEGER REFERENCES sources(id), evidence_ref TEXT DEFAULT '', observed_at TEXT NOT NULL, note TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS conflicts(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL, attribute TEXT NOT NULL, description TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', resolution TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS claims(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, text TEXT NOT NULL, confidence TEXT NOT NULL DEFAULT 'medium', status TEXT NOT NULL DEFAULT 'provisional', support_json TEXT NOT NULL DEFAULT '[]', counterarguments TEXT DEFAULT '', created_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS decisions(id INTEGER PRIMARY KEY, session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, candidate_id INTEGER REFERENCES candidates(id) ON DELETE SET NULL, score REAL, rationale TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'provisional', created_at TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_obs_ca ON observations(candidate_id,attribute);
    CREATE INDEX IF NOT EXISTS idx_conflict_status ON conflicts(session_id,status);
    '''); return c
