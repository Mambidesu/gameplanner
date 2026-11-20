"""SQLite 연결과 스키마 (API명세서 6절).

계획·Memory(app.db)와 실행 로그(logs.db)를 다른 파일로 나눈다. 로그 저장이 실패하거나 잠겨도
계획 저장과 대화에 영향이 없게 하기 위함이다. 요청마다 연결을 새로 열어 스레드 문제를 피한다.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS plans (
  plan_id              INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id           TEXT    NOT NULL,
  game_name            TEXT    NOT NULL,
  igdb_id              INTEGER,
  steam_appid          INTEGER NOT NULL,
  play_date            TEXT    NOT NULL,
  start_time           TEXT    NOT NULL,
  end_time             TEXT    NOT NULL,
  participant_count    INTEGER NOT NULL,
  participants         TEXT    NOT NULL DEFAULT '[]',
  max_players          INTEGER,
  player_basis         TEXT,
  price_per_person_krw INTEGER NOT NULL,
  total_cost_krw       INTEGER NOT NULL,
  budget_krw           INTEGER,
  price_checked_at     TEXT    NOT NULL,
  store_url            TEXT,
  memo                 TEXT,
  created_at           TEXT    NOT NULL,
  updated_at           TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_plans_date ON plans(play_date, start_time);
CREATE TABLE IF NOT EXISTS session_memory (
  session_id  TEXT PRIMARY KEY,
  memory      TEXT NOT NULL,
  updated_at  TEXT NOT NULL
);
"""

LOGS_SCHEMA = """
CREATE TABLE IF NOT EXISTS log_events (
  event_id    TEXT PRIMARY KEY,
  session_id  TEXT    NOT NULL,
  run_id      TEXT    NOT NULL,
  seq         INTEGER NOT NULL,
  ts          TEXT    NOT NULL,
  type        TEXT    NOT NULL,
  node        TEXT,
  payload     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_log_events_session ON log_events(session_id, run_id, seq);
-- 심화 F3020: 규칙 판정과 LLM 진단을 다른 테이블에 둔다 (진단이 경고 수에 섞이지 않게)
CREATE TABLE IF NOT EXISTS run_inspections (
  run_id         TEXT PRIMARY KEY,
  session_id     TEXT    NOT NULL,
  verdict        TEXT    NOT NULL,          -- normal | anomaly | indeterminate
  warning_count  INTEGER NOT NULL,
  rules          TEXT    NOT NULL,          -- JSON
  checked_at     TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_run_inspections_session ON run_inspections(session_id, checked_at);
CREATE TABLE IF NOT EXISTS run_diagnoses (
  run_id      TEXT PRIMARY KEY,
  session_id  TEXT NOT NULL,
  status      TEXT NOT NULL,                -- done | failed
  text        TEXT,
  reason      TEXT,
  model       TEXT,
  created_at  TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: Path, schema: str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.executescript(schema)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()
