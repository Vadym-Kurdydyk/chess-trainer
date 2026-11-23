"""Download every game of a chess.com player into the local SQLite database.

Usage:
    python fetch_games.py twizie
    python fetch_games.py twizie --csv data/twizie_games.csv

Finished months are cached in the `archives` table and never downloaded again;
only the current month is refetched, so rerunning is cheap.
"""

import argparse
import re
import time
from datetime import datetime, timezone

import pandas as pd
import requests

import db

API = "https://api.chess.com/pub/player/{user}/games/archives"
HEADERS = {"User-Agent": "chess-trainer/0.1 (personal game analysis)"}


def get_json(session: requests.Session, url: str, retries: int = 5) -> dict:
    for attempt in range(retries):
        r = session.get(url, headers=HEADERS, timeout=30)
        if r.status_code == 429:  # rate limited: back off and retry
            time.sleep(2 ** attempt)
            continue
        r.raise_for_status()
        return r.json()
    raise RuntimeError(f"still rate limited after {retries} tries: {url}")


def month_is_complete(archive_url: str) -> bool:
    year, month = map(int, archive_url.rstrip("/").split("/")[-2:])
    now = datetime.now(timezone.utc)
    return (year, month) < (now.year, now.month)


def pgn_header(pgn: str, key: str) -> str | None:
    m = re.search(rf'\[{key} "([^"]*)"\]', pgn or "")
    return m.group(1) if m else None


def game_row(g: dict, username: str) -> dict:
    white, black = g.get("white", {}), g.get("black", {})
    pgn = g.get("pgn", "")
    eco_url = g.get("eco") or pgn_header(pgn, "ECOUrl") or ""
    acc = g.get("accuracies") or {}
    if white.get("username", "").lower() == username:
        color = "white"
    elif black.get("username", "").lower() == username:
        color = "black"
    else:
        color = None
    return {
        "id": g.get("uuid") or g["url"],
        "username": username,
        "url": g.get("url"),
        "player_color": color,
        "white": white.get("username"),
        "black": black.get("username"),
        "white_elo": white.get("rating"),
        "black_elo": black.get("rating"),
        "white_result": white.get("result"),
        "black_result": black.get("result"),
        "result": pgn_header(pgn, "Result"),
        "time_control": g.get("time_control"),
        "time_class": g.get("time_class"),
        "rules": g.get("rules"),
        "rated": int(bool(g.get("rated"))),
        "eco": pgn_header(pgn, "ECO"),
        "opening": eco_url.rstrip("/").split("/")[-1].replace("-", " ") or None,
        "start_time": g.get("start_time"),
        "end_time": g.get("end_time"),
        "white_accuracy": acc.get("white"),
        "black_accuracy": acc.get("black"),
        "pgn": pgn,
    }


def save_games(conn, rows: list[dict]) -> int:
    if not rows:
        return 0
    cols = list(rows[0].keys())
    # Upsert, but never wipe an existing analysis marker.
    sql = (
        f"INSERT INTO games ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))}) "
        f"ON CONFLICT(id) DO UPDATE SET "
        + ", ".join(f"{c}=excluded.{c}" for c in cols if c != "id")
    )
    before = conn.total_changes
    conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
    return conn.total_changes - before


def fetch(username: str, conn) -> int:
    username = username.lower()
    done = {
        r["url"]
        for r in conn.execute(
            "SELECT url FROM archives WHERE username=? AND complete=1", (username,)
        )
    }
    total = 0
    with requests.Session() as s:
        archives = get_json(s, API.format(user=username))["archives"]
        todo = [a for a in archives if a not in done]
        print(f"{username}: {len(archives)} monthly archives, {len(todo)} to download")
        for url in todo:
            games = get_json(s, url).get("games", [])
            n = save_games(conn, [game_row(g, username) for g in games])
            conn.execute(
                "INSERT OR REPLACE INTO archives VALUES (?, ?, ?, ?)",
                (username, url, int(time.time()), int(month_is_complete(url))),
            )
            conn.commit()
            total += n
            print(f"  {url.split('/games/')[-1]}: {len(games)} games")
    return total


def export_csv(conn, username: str, path: str) -> None:
    df = pd.read_sql_query(
        "SELECT * FROM games WHERE username=? ORDER BY end_time",
        conn,
        params=(username.lower(),),
    )
    df.to_csv(path, index=False)
    print(f"wrote {len(df)} games to {path}")


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("username")
    p.add_argument("--db", default=db.DEFAULT_DB)
    p.add_argument("--csv", help="also export the player's games to this CSV path")
    args = p.parse_args()

    conn = db.connect(args.db)
    fetch(args.username, conn)
    count = conn.execute(
        "SELECT COUNT(*) FROM games WHERE username=?", (args.username.lower(),)
    ).fetchone()[0]
    print(f"{count} games stored for {args.username} in {args.db}")
    if args.csv:
        export_csv(conn, args.username, args.csv)


if __name__ == "__main__":
    main()
