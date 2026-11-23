"""Run Stockfish over every move of the stored games and save per-move evaluations.

Usage:
    python analyze_games.py twizie                 # all unanalyzed games, depth 16
    python analyze_games.py twizie --depth 20 --limit 10
    python analyze_games.py twizie --reanalyze     # redo games analyzed at a lower depth

Each game is committed as soon as it finishes, so the run can be stopped and resumed.
"""

import argparse
import io
import math
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import chess
import chess.engine
import chess.pgn

import db

STOCKFISH = Path(__file__).resolve().parent / "stockfish" / "stockfish-windows-x86-64-universal.exe"
MATE_CP = 10000
PV_LEN = 8


# --- scoring helpers (lichess formulas) -------------------------------------

def win_pct(cp: int) -> float:
    """Win chance 0-100 for a centipawn score from the mover's point of view."""
    cp = max(-1000, min(1000, cp))
    return 50 + 50 * (2 / (1 + math.exp(-0.00368208 * cp)) - 1)


def move_accuracy(win_loss: float) -> float:
    return max(0.0, min(100.0, 103.1668 * math.exp(-0.04354 * win_loss) - 3.1669))


def classify(win_loss: float, is_best: bool) -> str:
    # lichess judges on a drop in winning chances of .1/.2/.3 on a -1..1 scale
    if is_best:
        return "best"
    if win_loss >= 15:
        return "blunder"
    if win_loss >= 10:
        return "mistake"
    if win_loss >= 5:
        return "inaccuracy"
    return "good"


def parse_time_control(tc: str | None) -> tuple[float | None, float]:
    """'600+5' -> (600, 5); daily '1/86400' -> (None, 0)."""
    if not tc or "/" in tc:
        return None, 0.0
    base, _, inc = tc.partition("+")
    try:
        return float(base), float(inc or 0)
    except ValueError:  # chess.com sometimes reports '?' or '-'
        return None, 0.0


# --- engine management -------------------------------------------------------

_local = threading.local()
_engines: list[chess.engine.SimpleEngine] = []
_engines_lock = threading.Lock()


def engine_for_thread(threads: int, hash_mb: int) -> chess.engine.SimpleEngine:
    eng = getattr(_local, "engine", None)
    if eng is None:
        eng = chess.engine.SimpleEngine.popen_uci(str(STOCKFISH))
        eng.configure({"Threads": threads, "Hash": hash_mb})
        _local.engine = eng
        with _engines_lock:
            _engines.append(eng)
    return eng


def evaluate(engine, board: chess.Board, limit, game_key) -> tuple[chess.engine.PovScore, list, int]:
    """Score (white POV wrapper), principal variation and depth for a position."""
    if board.is_checkmate():
        # side to move is mated
        return chess.engine.PovScore(chess.engine.Mate(0), board.turn), [], 0
    if board.is_game_over(claim_draw=False):
        return chess.engine.PovScore(chess.engine.Cp(0), board.turn), [], 0
    info = engine.analyse(board, limit, game=game_key)
    return info["score"], info.get("pv", []), info.get("depth", 0)


def pov_values(score: chess.engine.PovScore, color: chess.Color) -> tuple[int, int | None]:
    s = score.pov(color)
    return s.score(mate_score=MATE_CP), s.mate()


# --- per-game analysis -------------------------------------------------------

def analyze_game(row: dict, depth: int, threads: int, hash_mb: int) -> list[tuple]:
    game = chess.pgn.read_game(io.StringIO(row["pgn"]))
    if game is None:
        return []
    engine = engine_for_thread(threads, hash_mb)
    limit = chess.engine.Limit(depth=depth)
    base, inc = parse_time_control(row["time_control"])

    board = game.board()
    nodes = list(game.mainline())
    # evaluate every position once: position i is "before" move i+1 and "after" move i
    boards = [board.copy()]
    for node in nodes:
        board.push(node.move)
        boards.append(board.copy())
    evals = [evaluate(engine, b, limit, row["id"]) for b in boards]

    last_clock = {chess.WHITE: base, chess.BLACK: base}
    out = []
    for i, node in enumerate(nodes):
        before, after = boards[i], boards[i + 1]
        mover = before.turn
        move = node.move

        score_b, pv_b, d_b = evals[i]
        score_a, pv_a, _ = evals[i + 1]
        cp_b, mate_b = pov_values(score_b, mover)
        cp_a, mate_a = pov_values(score_a, mover)

        best = pv_b[0] if pv_b else None
        is_best = best == move
        w_b, w_a = win_pct(cp_b), win_pct(cp_a)
        loss = 0.0 if is_best else max(0.0, w_b - w_a)

        clock = node.clock()
        spent = None
        if clock is not None and last_clock[mover] is not None:
            spent = round(max(0.0, last_clock[mover] - clock + inc), 1)
        if clock is not None:
            last_clock[mover] = clock

        out.append((
            row["id"], i + 1, before.fullmove_number,
            "white" if mover == chess.WHITE else "black",
            before.san(move), move.uci(), before.fen(),
            clock, spent,
            cp_b, cp_a, mate_b, mate_a,
            best.uci() if best else None,
            before.san(best) if best else None,
            before.variation_san(pv_b[:PV_LEN]) if pv_b else None,
            after.variation_san(pv_a[:PV_LEN]) if pv_a else None,
            round(w_b, 2), round(w_a, 2), round(loss, 2),
            round(move_accuracy(loss), 2), classify(loss, is_best), d_b,
        ))
    return out


INSERT_MOVE = f"INSERT INTO moves VALUES ({', '.join('?' * 23)})"


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("username")
    p.add_argument("--db", default=db.DEFAULT_DB)
    p.add_argument("--depth", type=int, default=16)
    p.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2),
                   help="parallel Stockfish processes (default: half your CPU threads)")
    p.add_argument("--threads", type=int, default=1, help="threads per Stockfish process")
    p.add_argument("--hash", type=int, default=128, help="hash MB per Stockfish process")
    p.add_argument("--limit", type=int, help="analyze at most this many games")
    p.add_argument("--reanalyze", action="store_true",
                   help="also redo games analyzed at a lower depth")
    args = p.parse_args()

    if not STOCKFISH.exists():
        raise SystemExit(f"Stockfish not found at {STOCKFISH}")

    conn = db.connect(args.db)
    cond = "analyzed_depth IS NULL"
    if args.reanalyze:
        cond = f"(analyzed_depth IS NULL OR analyzed_depth < {args.depth})"
    sql = (f"SELECT id, pgn, time_control FROM games WHERE username=? AND rules='chess' "
           f"AND {cond} ORDER BY end_time DESC")
    if args.limit:
        sql += f" LIMIT {args.limit}"
    games = [dict(r) for r in conn.execute(sql, (args.username.lower(),))]
    print(f"{len(games)} games to analyze at depth {args.depth} with {args.workers} workers")

    start, done, plies = time.time(), 0, 0
    try:
        with ThreadPoolExecutor(args.workers) as pool:
            futures = {pool.submit(analyze_game, g, args.depth, args.threads, args.hash): g
                       for g in games}
            for fut in as_completed(futures):
                g = futures[fut]
                try:
                    rows = fut.result()
                except Exception as e:  # keep going; one bad PGN shouldn't stop the run
                    print(f"  failed {g['id']}: {e!r}")
                    continue
                conn.execute("DELETE FROM moves WHERE game_id=?", (g["id"],))
                conn.executemany(INSERT_MOVE, rows)
                conn.execute("UPDATE games SET analyzed_depth=? WHERE id=?", (args.depth, g["id"]))
                conn.commit()
                done += 1
                plies += len(rows)
                rate = plies / (time.time() - start)
                print(f"  [{done}/{len(games)}] {len(rows)} moves  ({rate:.1f} moves/s)")
    finally:
        for eng in _engines:
            eng.quit()
    print(f"analyzed {done} games, {plies} moves in {time.time() - start:.0f}s")


if __name__ == "__main__":
    main()
