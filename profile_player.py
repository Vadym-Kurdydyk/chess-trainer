"""Build a playstyle profile for a player from their analyzed games.

Usage:
    python profile_player.py twizie            # writes data/profiles/twizie.json and prints a summary
    python profile_player.py twizie --recent 30   # also compare the last 30 games

The profile is meant to be pasted into the LLM prompt, not trained into the model,
so it can be rebuilt whenever new games come in.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import chess

import db
from facts import base_time_of, move_facts, phase

LOSS_REASONS = {"checkmated": "checkmated", "resigned": "resigned", "timeout": "lost on time",
                "abandoned": "abandoned"}
DRAW_RESULTS = {"agreed", "repetition", "stalemate", "insufficient", "50move", "timevsinsufficient"}
ERRORS = ("inaccuracy", "mistake", "blunder")
TAG_NAMES = {   # facts.py tag -> how it reads in the profile
    "hung_material": "left material hanging",
    "missed_tactic": "missed a winning tactic",
    "missed_fork": "missed a fork",
    "missed_mate": "missed a mate",
    "allows_fork": "walked into a fork",
    "allows_pin": "walked into a pin",
    "allows_mate": "allowed a forced mate",
}


def opening_family(name: str | None) -> str:
    """'Giuoco Piano Game 4.Nc3' -> 'Giuoco Piano Game'."""
    if not name:
        return "Unknown"
    return re.split(r"\s+\d+\.", name)[0].strip()


def pct(a: float, b: float) -> float | None:
    return round(100 * a / b, 1) if b else None


def score_pct(results: list[str]) -> float | None:
    pts = sum(1 if r == "win" else 0.5 if r == "draw" else 0 for r in results)
    return pct(pts, len(results))


def outcome(game: dict) -> tuple[str, str]:
    me = game[f"{game['player_color']}_result"]
    them = game["black_result" if game["player_color"] == "white" else "white_result"]
    if me == "win":
        return "win", {"checkmated": "won by checkmate", "resigned": "opponent resigned",
                       "timeout": "won on time", "abandoned": "opponent abandoned"}.get(them, f"won ({them})")
    if me in DRAW_RESULTS:
        return "draw", me
    return "loss", LOSS_REASONS.get(me, me)


def move_stats(rows: list[dict]) -> dict:
    n = len(rows)
    c = Counter(r["classification"] for r in rows)
    return {
        "moves": n,
        "avg_accuracy": round(sum(r["accuracy"] for r in rows) / n, 1) if n else None,
        "blunders_per_100": pct(c["blunder"], n),
        "mistakes_per_100": pct(c["mistake"], n),
        "inaccuracies_per_100": pct(c["inaccuracy"], n),
    }


def build_profile(conn, username: str, recent: int = 20) -> dict:
    username = username.lower()
    games = [dict(g) for g in conn.execute(
        "SELECT * FROM games WHERE username=? AND analyzed_depth IS NOT NULL "
        "AND player_color IS NOT NULL ORDER BY end_time", (username,))]
    if not games:
        raise SystemExit(f"no analyzed games for {username}; run analyze_games.py first")
    by_id = {g["id"]: g for g in games}

    moves = defaultdict(list)
    for m in conn.execute(
            "SELECT m.* FROM moves m JOIN games g ON g.id=m.game_id "
            "WHERE g.username=? AND m.color=g.player_color ORDER BY m.game_id, m.ply", (username,)):
        moves[m["game_id"]].append(dict(m))

    profile: dict = {"username": username, "games_analyzed": len(games)}

    # --- ratings & results ---------------------------------------------------
    ratings = {}
    for g in games:
        elo = g[f"{g['player_color']}_elo"]
        r = ratings.setdefault(g["time_class"], {"games": 0, "first": elo, "peak": elo})
        r["games"] += 1
        r["current"] = elo
        r["peak"] = max(r["peak"], elo)
    profile["ratings"] = ratings

    res_by_color = defaultdict(list)
    endings = Counter()
    for g in games:
        res, how = outcome(g)
        g["_res"] = res
        res_by_color[g["player_color"]].append(res)
        endings[how] += 1
    profile["results"] = {
        color: {"games": len(rs), **Counter(rs), "score_pct": score_pct(rs)}
        for color, rs in res_by_color.items()
    }
    profile["how_games_end"] = dict(endings.most_common())

    # --- openings ------------------------------------------------------------
    openings = defaultdict(lambda: defaultdict(list))
    for g in games:
        openings[g["player_color"]][opening_family(g["opening"])].append(g["_res"])
    profile["openings"] = {
        color: [{"opening": name, "games": len(rs), "score_pct": score_pct(rs)}
                for name, rs in sorted(fams.items(), key=lambda kv: -len(kv[1]))[:6]]
        for color, fams in openings.items()
    }

    # --- accuracy by phase, time management, error types ---------------------
    all_moves, by_phase = [], defaultdict(list)
    pressure, calm = [], []
    think_by_phase = defaultdict(list)
    error_tags = Counter()
    errors_total = 0
    castle_moves, castle_side, early_queen = [], Counter(), 0
    for gid, rows in moves.items():
        g = by_id[gid]
        base = base_time_of(g)
        queen_moved_early = False
        castled = False
        for r in rows:
            board = chess.Board(r["fen_before"])
            ph = phase(board)
            r["_phase"] = ph
            all_moves.append(r)
            by_phase[ph].append(r)
            if r["time_spent"] is not None and g["time_class"] != "daily":
                think_by_phase[ph].append(r["time_spent"])
            if r["clock"] is not None and base:
                (pressure if r["clock"] < max(30, 0.1 * base) else calm).append(r)

            mv = chess.Move.from_uci(r["uci"])
            piece = board.piece_at(mv.from_square)
            if board.is_castling(mv) and not castled:
                castled = True
                castle_moves.append(r["move_number"])
                castle_side["kingside" if chess.square_file(mv.to_square) == 6 else "queenside"] += 1
            if piece.piece_type == chess.QUEEN and r["move_number"] <= 5:
                queen_moved_early = True

            if r["classification"] in ("mistake", "blunder"):
                errors_total += 1
                for t in move_facts(r, base)["tags"]:
                    if t not in ("time_pressure", "castled", "fork", "pin"):
                        error_tags[t] += 1
        early_queen += queen_moved_early

    profile["overall"] = move_stats(all_moves)
    profile["by_phase"] = {ph: move_stats(by_phase[ph]) for ph in ("opening", "middlegame", "endgame")}
    profile["time_management"] = {
        "avg_seconds_per_move": {ph: round(sum(v) / len(v), 1) for ph, v in think_by_phase.items() if v},
        "under_time_pressure": move_stats(pressure),
        "normal": move_stats(calm),
        "games_lost_on_time_pct": pct(endings.get("lost on time", 0), len(games)),
    }
    profile["mistake_patterns"] = {
        "mistakes_and_blunders": errors_total,
        "share_pct": {TAG_NAMES.get(t, t): pct(n, errors_total) for t, n in error_tags.most_common()},
        "note": "a move can have several patterns; the rest are positional/strategic errors",
    }
    profile["habits"] = {
        "castled_pct": pct(len(castle_moves), len(moves)),
        "avg_castle_move": round(sum(castle_moves) / len(castle_moves), 1) if castle_moves else None,
        "castle_side": dict(castle_side),
        "queen_out_by_move_5_pct": pct(early_queen, len(moves)),
    }

    # --- recent form ---------------------------------------------------------
    if len(games) > recent:
        recent_ids = {g["id"] for g in games[-recent:]}
        profile[f"last_{recent}_games"] = {
            **move_stats([r for r in all_moves if r["game_id"] in recent_ids]),
            "score_pct": score_pct([g["_res"] for g in games[-recent:]]),
        }
    return profile


def summary_text(p: dict) -> str:
    """Compact plain-text version of the profile for the LLM prompt."""
    lines = [f"Player: {p['username']} ({p['games_analyzed']} analyzed games)"]
    rat = ", ".join(f"{tc} {r['current']} (peak {r['peak']}, {r['games']} games)"
                    for tc, r in sorted(p["ratings"].items(), key=lambda kv: -kv[1]["games"]))
    lines.append(f"Ratings: {rat}")
    o = p["overall"]
    lines.append(f"Overall accuracy {o['avg_accuracy']}%, {o['blunders_per_100']} blunders and "
                 f"{o['mistakes_per_100']} mistakes per 100 moves")
    ph = "; ".join(f"{k} {v['avg_accuracy']}% acc, {v['blunders_per_100']} blunders/100"
                   for k, v in p["by_phase"].items() if v["moves"])
    lines.append(f"By phase: {ph}")
    tm = p["time_management"]
    if tm["under_time_pressure"]["moves"]:
        lines.append(f"Time pressure: {tm['under_time_pressure']['blunders_per_100']} blunders/100 when low "
                     f"on time vs {tm['normal']['blunders_per_100']} normally; "
                     f"{tm['games_lost_on_time_pct']}% of games lost on time")
    if tm["avg_seconds_per_move"]:
        lines.append("Avg think time: " + ", ".join(f"{k} {v}s" for k, v in tm["avg_seconds_per_move"].items()))
    pats = ", ".join(f"{k} {v}%" for k, v in list(p["mistake_patterns"]["share_pct"].items())[:5])
    lines.append(f"Most common error patterns (share of mistakes+blunders): {pats or 'n/a'}")
    for color in ("white", "black"):
        ops = p["openings"].get(color, [])[:3]
        if ops:
            lines.append(f"Openings as {color}: " + "; ".join(
                f"{x['opening']} ({x['games']} games, {x['score_pct']}% score)" for x in ops))
    h = p["habits"]
    lines.append(f"Habits: castles in {h['castled_pct']}% of games (avg move {h['avg_castle_move']}), "
                 f"queen out by move 5 in {h['queen_out_by_move_5_pct']}% of games")
    ends = ", ".join(f"{k} {v}" for k, v in list(p["how_games_end"].items())[:5])
    lines.append(f"How games end: {ends}")
    return "\n".join(lines)


def load_or_build(conn, username: str) -> dict:
    path = db.ROOT / "data" / "profiles" / f"{username.lower()}.json"
    if path.exists():
        return json.loads(path.read_text())
    return build_profile(conn, username)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("username")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    ap.add_argument("--recent", type=int, default=20)
    args = ap.parse_args()

    conn = db.connect(args.db)
    profile = build_profile(conn, args.username, args.recent)
    out = Path(db.ROOT / "data" / "profiles" / f"{args.username.lower()}.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(profile, indent=2))
    print(summary_text(profile))
    print(f"\nfull profile written to {out}")


if __name__ == "__main__":
    main()
