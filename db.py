"""Local SQLite storage for fetched games and per-move engine analysis."""

import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_DB = ROOT / "data" / "chess.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS archives (
    username    TEXT NOT NULL,
    url         TEXT NOT NULL,          -- monthly archive URL from the games API
    fetched_at  INTEGER NOT NULL,       -- unix time of last fetch
    complete    INTEGER NOT NULL,       -- 1 = month is over, never refetch
    PRIMARY KEY (username, url)
);

CREATE TABLE IF NOT EXISTS games (
    id            TEXT PRIMARY KEY,     -- game uuid from the site
    username      TEXT NOT NULL,        -- the player we fetched for (lowercase)
    url           TEXT,
    player_color  TEXT,                 -- 'white' / 'black' from username's view
    white         TEXT,
    black         TEXT,
    white_elo     INTEGER,
    black_elo     INTEGER,
    white_result  TEXT,                 -- win, checkmated, resigned, timeout, ...
    black_result  TEXT,
    result        TEXT,                 -- 1-0 / 0-1 / 1/2-1/2
    time_control  TEXT,
    time_class    TEXT,                 -- bullet / blitz / rapid / daily
    rules         TEXT,                 -- chess / chess960 / ...
    rated         INTEGER,
    eco           TEXT,                 -- e.g. B00
    opening       TEXT,                 -- from ECOUrl slug
    start_time    INTEGER,
    end_time      INTEGER,
    white_accuracy REAL,                -- the site's own, when available
    black_accuracy REAL,
    pgn           TEXT,
    analyzed_depth INTEGER              -- NULL until analyze_games.py processes it
);
CREATE INDEX IF NOT EXISTS games_user_time ON games(username, end_time);

CREATE TABLE IF NOT EXISTS moves (
    game_id        TEXT NOT NULL REFERENCES games(id),
    ply            INTEGER NOT NULL,    -- 1 = white's first move
    move_number    INTEGER NOT NULL,
    color          TEXT NOT NULL,       -- side that played the move
    san            TEXT NOT NULL,
    uci            TEXT NOT NULL,
    fen_before     TEXT NOT NULL,
    clock          REAL,                -- seconds left after the move
    time_spent     REAL,                -- seconds used on the move
    -- evals are from the MOVER's point of view, in centipawns (mate -> +/-10000)
    eval_before    INTEGER,
    eval_after     INTEGER,
    mate_before    INTEGER,             -- moves to mate for mover (neg = getting mated)
    mate_after     INTEGER,
    best_uci       TEXT,
    best_san       TEXT,
    best_pv        TEXT,                -- engine's best line in SAN
    reply_pv       TEXT,                -- engine's line after the move actually played
    win_before     REAL,                -- mover's win chance, 0-100
    win_after      REAL,
    win_loss       REAL,                -- win_before - win_after (>= 0)
    accuracy       REAL,                -- lichess-style per-move accuracy 0-100
    classification TEXT,                -- best / good / inaccuracy / mistake / blunder
    depth          INTEGER,
    PRIMARY KEY (game_id, ply)
);

CREATE TABLE IF NOT EXISTS explanations (
    game_id     TEXT NOT NULL REFERENCES games(id),
    ply         INTEGER NOT NULL,
    model       TEXT NOT NULL,              -- Ollama model that wrote it
    text        TEXT NOT NULL,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (game_id, ply, model)
);
"""


def connect(path: Path | str = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    return conn
