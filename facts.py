"""Turn a stored move + Stockfish lines into verified, plain facts an LLM can explain.

The LLM never has to calculate: everything here is derived from the engine's lines
and python-chess board state, so explanations built on it can't invent tactics.

Usage:
    python facts.py <game_id or game URL>           # facts for that game's mistakes
    python facts.py <game_id> --ply 27                   # one move
"""

import argparse
import json

import chess

import db

VALUE = {chess.PAWN: 1, chess.KNIGHT: 3, chess.BISHOP: 3, chess.ROOK: 5, chess.QUEEN: 9, chess.KING: 0}
NAME = {chess.PAWN: "pawn", chess.KNIGHT: "knight", chess.BISHOP: "bishop",
        chess.ROOK: "rook", chess.QUEEN: "queen", chess.KING: "king"}
PV_PLIES = 6          # how far along an engine line we count material
TIME_PRESSURE_S = 30  # absolute floor for "low on time"


# --- board helpers -----------------------------------------------------------

def material(board: chess.Board, color: chess.Color) -> int:
    return sum(VALUE[p.piece_type] for p in board.piece_map().values() if p.color == color)


def non_pawn_material(board: chess.Board) -> int:
    return sum(VALUE[p.piece_type] for p in board.piece_map().values()
               if p.piece_type not in (chess.PAWN, chess.KING))


def phase(board: chess.Board) -> str:
    if non_pawn_material(board) <= 26:
        return "endgame"
    if board.fullmove_number <= 10:
        return "opening"
    return "middlegame"


def piece_on(board: chess.Board, sq: int) -> str:
    p = board.piece_at(sq)
    return f"{NAME[p.piece_type]} on {chess.square_name(sq)}"


def describe_move(board: chess.Board, move: chess.Move) -> str:
    """'knight from g1 to f3, captures the pawn on f3, gives check'."""
    p = board.piece_at(move.from_square)
    if board.is_castling(move):
        text = "castles " + ("kingside" if chess.square_file(move.to_square) == 6 else "queenside")
    else:
        text = f"{NAME[p.piece_type]} {chess.square_name(move.from_square)}-{chess.square_name(move.to_square)}"
    if board.is_en_passant(move):
        text += ", captures a pawn en passant"
    elif board.is_capture(move):
        text += f", captures the {piece_on(board, move.to_square)}"
    if move.promotion:
        text += f", promotes to a {NAME[move.promotion]}"
    if board.gives_check(move):
        b = board.copy()
        b.push(move)
        text += ", checkmate" if b.is_checkmate() else ", gives check"
    return text


def line_outcome(board: chess.Board, pv_san: str | None, pov: chess.Color,
                 max_plies: int = PV_PLIES) -> dict:
    """Play a SAN line and report the material swing for `pov`.

    Plays at least `max_plies`, then keeps going while the next move is a capture or
    answers a check, so an exchange is never counted half-finished.
    """
    if not pv_san:
        return {"moves": [], "material_change": 0}
    b = board.copy()
    start = material(b, pov) - material(b, not pov)
    played = []
    for tok in pv_san.split():
        if tok[0].isdigit():         # move numbers like "12." or "12..."
            tok = tok.split(".")[-1]
            if not tok:
                continue
        try:
            mv = b.parse_san(tok)
        except ValueError:
            break
        if len(played) >= max_plies and not (b.is_capture(mv) or b.is_check()):
            break
        played.append(tok)
        b.push(mv)
    end = material(b, pov) - material(b, not pov)
    return {"moves": played, "material_change": end - start, "mate": b.is_checkmate()}


def forks(board: chess.Board, sq: int) -> list[str]:
    """Enemy targets attacked by the piece on `sq` that it profits from hitting."""
    p = board.piece_at(sq)
    targets = []
    for t in board.attacks(sq):
        victim = board.piece_at(t)
        if victim is None or victim.color == p.color:
            continue
        if victim.piece_type == chess.KING:
            targets.append(piece_on(board, t))
            continue
        defended = bool(board.attackers(victim.color, t))
        if VALUE[victim.piece_type] >= 3 and (VALUE[victim.piece_type] > VALUE[p.piece_type] or not defended):
            targets.append(piece_on(board, t))
    return targets if len(targets) >= 2 else []


def new_pins(before: chess.Board, after: chess.Board, victim_color: chess.Color) -> list[str]:
    """Pieces of `victim_color` that became pinned to their king by this move."""
    pins = []
    for sq, p in after.piece_map().items():
        if p.color != victim_color or p.piece_type == chess.KING:
            continue
        if after.is_pinned(victim_color, sq):
            was = before.piece_at(sq) == p and before.is_pinned(victim_color, sq)
            if not was:
                pins.append(piece_on(after, sq))
    return pins


def hanging(board: chess.Board, color: chess.Color) -> list[str]:
    """Pieces of `color` the side to move can take for free or with a cheaper piece."""
    out = []
    for mv in board.legal_moves:
        if not board.is_capture(mv) or board.is_en_passant(mv):
            continue
        victim = board.piece_at(mv.to_square)
        if victim is None or victim.color != color or victim.piece_type == chess.KING:
            continue
        attacker = board.piece_at(mv.from_square)
        b = board.copy()
        b.push(mv)
        recapture = any(b.is_capture(r) and r.to_square == mv.to_square for r in b.legal_moves)
        if not recapture or VALUE[attacker.piece_type] < VALUE[victim.piece_type]:
            desc = piece_on(board, mv.to_square)
            if desc not in out:
                out.append(desc)
    return out


# --- main entry --------------------------------------------------------------

def move_facts(m: dict, base_time: float | None = None) -> dict:
    """Facts for one row of the `moves` table (as a dict)."""
    before = chess.Board(m["fen_before"])
    mover = before.turn
    move = chess.Move.from_uci(m["uci"])
    after = before.copy()
    after.push(move)
    best = chess.Move.from_uci(m["best_uci"]) if m["best_uci"] else None
    is_best = best == move

    facts = {
        "move": f"{m['move_number']}{'.' if mover == chess.WHITE else '...'} {m['san']}",
        "side": m["color"],
        "classification": m["classification"],
        "phase": phase(before),
        "perspective": f"evals, win chances and material changes are from {m['color']}'s side "
                       f"(positive = good for {m['color']}; pawn=1, knight/bishop=3, rook=5, queen=9)",
        "eval_before": fmt_eval(m["eval_before"], m["mate_before"], m["color"]),
        "eval_after": fmt_eval(m["eval_after"], m["mate_after"], m["color"]),
        "win_chance_before": m["win_before"],
        "win_chance_after": m["win_after"],
        "played": describe_move(before, move),
        "tags": [],
    }

    # what the played move allowed (opponent's best reply along the engine line).
    # Material is counted from the position BEFORE the move, so a capture made by
    # the played move itself is included and comparable with the best line.
    played_gain = ((material(after, mover) - material(after, not mover))
                   - (material(before, mover) - material(before, not mover)))
    reply = line_outcome(after, m["reply_pv"], mover)
    reply["material_change"] += played_gain
    if reply["moves"]:
        reply_move = after.parse_san(reply["moves"][0])
        facts["opponent_best_reply"] = describe_move(after, reply_move)
        facts["opponent_line"] = " ".join(reply["moves"])
        facts["material_after_opponent_line"] = reply["material_change"]
        facts["opponent_line_mates"] = reply.get("mate", False)
        b = after.copy()
        b.push(reply_move)
        if f := forks(b, reply_move.to_square):
            facts["tags"].append("allows_fork")
            facts["opponent_fork_targets"] = f
        if p := new_pins(after, b, mover):
            facts["tags"].append("allows_pin")
            facts["pinned_after_reply"] = p

    if hung := hanging(after, mover):
        facts["left_hanging"] = hung
        if reply["material_change"] <= -2:
            facts["tags"].append("hung_material")

    already_lost = m["mate_before"] is not None and m["mate_before"] < 0
    if (m["mate_after"] or 0) < 0 and not already_lost:
        facts["tags"].append("allows_mate")
        facts["opponent_mates_in"] = -m["mate_after"]

    # what the best move would have done
    if best and not is_best:
        facts["best_move"] = before.san(best)
        facts["best_move_does"] = describe_move(before, best)
        bl = line_outcome(before, m["best_pv"], mover, PV_PLIES + 1)
        facts["best_line"] = " ".join(bl["moves"])
        facts["material_after_best_line"] = bl["material_change"]
        facts["best_line_mates"] = bl.get("mate", False)
        # material the played move gives up compared to the best line
        lost = bl["material_change"] - reply["material_change"]
        if lost >= 2:
            facts["material_lost_vs_best"] = lost
        b = before.copy()
        b.push(best)
        costly = (m["win_loss"] or 0) >= 5  # the alternative actually mattered
        if (f := forks(b, best.to_square)) and costly:
            facts["tags"].append("missed_fork")
            facts["best_move_fork_targets"] = f
        if bl["material_change"] >= 2 and lost >= 2 and "missed_fork" not in facts["tags"]:
            facts["tags"].append("missed_tactic")
        still_mating = m["mate_after"] is not None and m["mate_after"] > 0
        if (m["mate_before"] or 0) > 0 and not still_mating:
            facts["tags"].append("missed_mate")
            facts["had_mate_in"] = m["mate_before"]

    # things the played move did well (useful for "why was this good")
    if f := forks(after, move.to_square):
        facts["tags"].append("fork")
        facts["fork_targets"] = f
    if p := new_pins(before, after, not mover):
        facts["tags"].append("pin")
        facts["pinned"] = p
    if before.is_castling(move):
        facts["tags"].append("castled")

    if m["clock"] is not None:
        facts["clock_left_s"] = m["clock"]
        facts["time_spent_s"] = m["time_spent"]
        floor = max(TIME_PRESSURE_S, 0.1 * base_time) if base_time else TIME_PRESSURE_S
        if m["clock"] < floor:
            facts["tags"].append("time_pressure")
    return facts


def fmt_eval(cp: int | None, mate: int | None, side: str) -> str | None:
    """Eval from `side`'s point of view in words, e.g. 'black +3.69 (winning)'."""
    if mate is not None:
        if mate > 0:
            return f"{side} has mate in {mate}"
        return f"{side} is checkmated" if mate == 0 else f"{side} gets mated in {-mate}"
    if cp is None:
        return None
    a = abs(cp)
    verdict = ("equal" if a < 50 else "slightly better" if a < 150
               else "clearly better" if a < 300 else "winning")
    if cp < 0 and verdict != "equal":
        verdict = {"slightly better": "slightly worse", "clearly better": "clearly worse",
                   "winning": "losing"}[verdict]
    return f"{side} {cp / 100:+.2f} ({verdict})"


def resolve_game(conn, key: str) -> dict:
    row = conn.execute("SELECT * FROM games WHERE id=? OR url=? OR url LIKE ?",
                       (key, key, f"%/{key}")).fetchone()
    if row is None:
        raise SystemExit(f"no game matching {key!r}")
    return dict(row)


def base_time_of(game: dict) -> float | None:
    tc = game.get("time_control") or ""
    try:
        return float(tc.split("+")[0]) if "/" not in tc else None
    except ValueError:
        return None


def main():
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("game", help="game id, game URL, or numeric game number")
    p.add_argument("--ply", type=int)
    p.add_argument("--all", action="store_true", help="every move, not only mistakes")
    p.add_argument("--db", default=db.DEFAULT_DB)
    args = p.parse_args()

    conn = db.connect(args.db)
    game = resolve_game(conn, args.game)
    sql, params = "SELECT * FROM moves WHERE game_id=?", [game["id"]]
    if args.ply:
        sql += " AND ply=?"
        params.append(args.ply)
    elif not args.all:
        sql += " AND classification IN ('inaccuracy','mistake','blunder')"
    for m in conn.execute(sql + " ORDER BY ply", params):
        print(json.dumps(move_facts(dict(m), base_time_of(game)), indent=2))


if __name__ == "__main__":
    main()
