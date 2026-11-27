"""Build LLM prompts that explain a player's moves, from engine facts + player profile.

Usage:
    python explain.py <game id or URL>                    # prompts for the player's 3 worst moves
    python explain.py <game> --ply 23                     # one move
    python explain.py <game> --ollama                     # explain with the local model via Ollama
    python explain.py <game> --ollama --store             # ...and save to the explanations table
    python explain.py --recent 20 twizie --ollama --store # worst moves of the 20 latest games (web UI)
    python explain.py --dataset data/prompts.jsonl twizie # every mistake in every game -> JSONL
                                                          # (to label with a teacher model for fine-tuning)
"""

import argparse
import json
import time

import requests

import db
from facts import base_time_of, move_facts, resolve_game
from profile_player import TAG_NAMES, load_or_build, opening_family, summary_text

DEFAULT_MODEL = "chess-coach"  # fine-tuned qwen3.5:4b (finetune/); use --ollama qwen3.5:4b without it

SYSTEM_PROMPT = """You are a friendly chess coach reviewing a student's own game.
You are given verified facts from Stockfish and a board analyzer, plus a profile of the student.

Rules:
- Use ONLY the facts given. Never invent moves, variations, threats or evaluations.
- Material numbers are exact (pawn=1, knight/bishop=3, rook=5, queen=9). Never say a piece is
  won or lost unless the facts give 3 or more points; 1 point is just a pawn.
- If the facts say there was no direct tactic, explain it as a positional mistake: the better
  move kept a better position. Do not make up threats.
- Mention a recurring pattern ONLY if the facts list one under "Recurring pattern".
- Mention concrete moves from the given lines in SAN when they help.
- Talk to the student as "you". Pitch it at their rating: simple ideas, no engine jargon,
  no centipawn numbers.
- 2-4 sentences. No headings, no lists."""

TACTIC_TAGS = {"hung_material", "missed_tactic", "missed_fork", "missed_mate",
               "allows_fork", "allows_pin", "allows_mate"}
RECURRING_MIN_PCT = 10   # only call a pattern "recurring" above this share of errors
PIECE_WORTH = {1: "a pawn", 2: "two pawns", 3: "a knight or bishop", 5: "a rook", 9: "a queen"}


def game_context(game: dict) -> str:
    me = game["player_color"]
    opp = "black" if me == "white" else "white"
    return (f"{game['time_class']} game ({game['time_control']}), student played {me} "
            f"rated {game[f'{me}_elo']} vs {game[opp]} rated {game[f'{opp}_elo']}. "
            f"Opening: {opening_family(game['opening'])}. Result: {game['result']}.")


def material_phrase(n: int, side: str) -> str:
    if n == 0:
        return "material ends up even"
    worth = PIECE_WORTH.get(abs(n))
    pts = f"{abs(n)} point{'s' if abs(n) != 1 else ''} of material" + (f" ({worth})" if worth else "")
    return f"{side} {'wins' if n > 0 else 'loses'} {pts}"


def facts_text(f: dict, profile: dict, student_color: str) -> str:
    """Render move facts as short, unambiguous sentences for a small model."""
    side = f["side"]
    other = "white" if side == "black" else "black"
    who = "the student" if side == student_color else "the opponent"

    def owned(pieces: list[str], color: str) -> str:
        return ", ".join(f"{color}'s {p}" for p in pieces)

    out = [
        f"Move {f['move']} was played by {side} ({who}). Engine verdict: {f['classification']}. "
        f"Game phase: {f['phase']}.",
        f"Before the move: {f['eval_before']}. After it: {f['eval_after']}. "
        f"{side.capitalize()}'s winning chances went from {f['win_chance_before']:.0f}% "
        f"to {f['win_chance_after']:.0f}%.",
        f"What the move did: {f['played']}.",
    ]
    if f.get("opponent_best_reply"):
        out.append(f"Opponent's best answer: {f['opponent_line'].split()[0]} "
                   f"({f['opponent_best_reply']}). Likely continuation: {f['opponent_line']}. "
                   + (f"That line ends with {side} checkmated." if f.get("opponent_line_mates") else
                      f"Counting from before the move to the end of that line, "
                      f"{material_phrase(f['material_after_opponent_line'], side)}."))
    if f.get("left_hanging") and "hung_material" in f["tags"]:
        out.append(f"After the move, {other} can take cheaply: {owned(f['left_hanging'], side)}.")
    if "allows_fork" in f["tags"]:
        out.append(f"{other.capitalize()}'s answer forks {owned(f['opponent_fork_targets'], side)}.")
    if "allows_pin" in f["tags"]:
        out.append(f"{other.capitalize()}'s answer pins {owned(f['pinned_after_reply'], side)} to the king.")
    if "allows_mate" in f["tags"]:
        out.append(f"The move allows a forced checkmate in {f['opponent_mates_in']}.")
    if f.get("best_move"):
        out.append(f"Better was {f['best_move']} ({f['best_move_does']}). Likely continuation: "
                   f"{f['best_line']}. "
                   + (f"That line ends with {side} delivering checkmate." if f.get("best_line_mates") else
                      f"Over that line, {material_phrase(f['material_after_best_line'], side)}."))
    if "missed_mate" in f["tags"]:
        out.append(f"{f['best_move']} started a forced checkmate in {f['had_mate_in']}.")
    if "missed_fork" in f["tags"]:
        out.append(f"{f['best_move']} would fork {owned(f['best_move_fork_targets'], other)}.")
    if not TACTIC_TAGS & set(f["tags"]):
        out.append("No direct tactic (hanging piece, fork, pin, mate or winning combination) was "
                   "found: this is a positional mistake, the better move keeps a better position.")
    if f.get("clock_left_s") is not None:
        out.append(f"Clock: {f['clock_left_s']:.0f}s left after the move, {f['time_spent_s']:.0f}s "
                   f"spent on it" + (" (low on time)." if "time_pressure" in f["tags"] else "."))

    shares = profile.get("mistake_patterns", {}).get("share_pct", {})
    matches = [(TAG_NAMES[t], shares.get(TAG_NAMES[t])) for t in f["tags"] if t in TAG_NAMES]
    matches = [(n, s) for n, s in matches if s and s >= RECURRING_MIN_PCT]
    if side == student_color and matches:
        for name, share in matches:
            out.append(f"Recurring pattern: '{name}' - {share}% of the student's mistakes and "
                       f"blunders are like this.")
    else:
        out.append("Recurring pattern: none.")
    return "\n".join(out)


def build_prompt(game: dict, move_row: dict, profile: dict) -> dict:
    facts = move_facts(move_row, base_time_of(game))
    user = (f"STUDENT PROFILE\n{summary_text(profile)}\n\n"
            f"GAME\n{game_context(game)}\n\n"
            f"MOVE FACTS\n{facts_text(facts, profile, game['player_color'])}\n\n"
            f"Explain the move {facts['move']} to the student.")
    return {"id": f"{game['id']}:{move_row['ply']}", "system": SYSTEM_PROMPT, "user": user,
            "facts": facts}


def ask_ollama(model: str, prompt: dict, host: str = "http://localhost:11434") -> str:
    r = requests.post(f"{host}/api/chat", timeout=300, json={
        "model": model,
        "stream": False,
        "messages": [{"role": "system", "content": prompt["system"]},
                     {"role": "user", "content": prompt["user"]}],
        "think": False,            # facts are precomputed; reasoning mode only adds latency
        "options": {"temperature": 0.3, "num_ctx": 4096},
    })
    r.raise_for_status()
    return r.json()["message"]["content"].strip()


def player_moves(conn, game_id: str, color: str, ply: int | None, top: int) -> list[dict]:
    if ply:
        rows = conn.execute("SELECT * FROM moves WHERE game_id=? AND ply=?", (game_id, ply))
    else:
        rows = conn.execute(
            "SELECT * FROM moves WHERE game_id=? AND color=? AND classification IN "
            "('inaccuracy','mistake','blunder') ORDER BY win_loss DESC LIMIT ?",
            (game_id, color, top))
    return [dict(r) for r in rows]


def export_dataset(conn, username: str, path: str, min_class: str) -> None:
    classes = {"inaccuracy": ("inaccuracy", "mistake", "blunder"),
               "mistake": ("mistake", "blunder"), "blunder": ("blunder",)}[min_class]
    profile = load_or_build(conn, username)
    games = {g["id"]: dict(g) for g in conn.execute(
        "SELECT * FROM games WHERE username=? AND analyzed_depth IS NOT NULL", (username.lower(),))}
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for m in conn.execute(
                f"SELECT m.* FROM moves m JOIN games g ON g.id=m.game_id WHERE g.username=? "
                f"AND m.color=g.player_color AND m.classification IN ({','.join('?' * len(classes))}) "
                f"ORDER BY g.end_time, m.ply", (username.lower(), *classes)):
            p = build_prompt(games[m["game_id"]], dict(m), profile)
            f.write(json.dumps({"id": p["id"], "game_id": m["game_id"], "system": p["system"],
                                "user": p["user"], "facts": p["facts"]}) + "\n")
            n += 1
    print(f"wrote {n} prompts to {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("game", nargs="?", help="game id or game URL")
    ap.add_argument("--ply", type=int)
    ap.add_argument("--top", type=int, default=3, help="how many of the worst moves to explain")
    ap.add_argument("--ollama", metavar="MODEL", nargs="?", const=DEFAULT_MODEL,
                    help=f"explain with a local Ollama model (default {DEFAULT_MODEL})")
    ap.add_argument("--dataset", nargs=2, metavar=("OUT.jsonl", "USERNAME"),
                    help="export prompts for all of a player's errors")
    ap.add_argument("--min-class", default="mistake", choices=("inaccuracy", "mistake", "blunder"))
    ap.add_argument("--recent", nargs=2, metavar=("N", "USERNAME"),
                    help="explain the worst moves of the player's N most recent games")
    ap.add_argument("--store", action="store_true",
                    help="save explanations to the database (shown by the web UI)")
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    conn = db.connect(args.db)
    if args.dataset:
        export_dataset(conn, args.dataset[1], args.dataset[0], args.min_class)
        return
    if args.store and not args.ollama:
        ap.error("--store needs --ollama")
    if args.recent:
        n, user = int(args.recent[0]), args.recent[1].lower()
        games = [dict(g) for g in conn.execute(
            "SELECT * FROM games WHERE username=? AND analyzed_depth IS NOT NULL "
            "ORDER BY end_time DESC LIMIT ?", (user, n))]
    elif args.game:
        games = [resolve_game(conn, args.game)]
    else:
        ap.error("give a game id/URL, or use --recent or --dataset")

    for game in games:
        if game["analyzed_depth"] is None:
            raise SystemExit("game not analyzed yet; run analyze_games.py first")
        profile = load_or_build(conn, game["username"])
        for m in player_moves(conn, game["id"], game["player_color"], args.ply, args.top):
            prompt = build_prompt(game, m, profile)
            print("=" * 80)
            if args.ollama:
                text = ask_ollama(args.ollama, prompt)
                print(f"{prompt['facts']['move']} ({m['classification']})\n\n{text}")
                if args.store:
                    conn.execute("INSERT OR REPLACE INTO explanations VALUES (?, ?, ?, ?, ?)",
                                 (game["id"], m["ply"], args.ollama, text, int(time.time())))
                    conn.commit()
            else:
                print(f"[system]\n{prompt['system']}\n\n[user]\n{prompt['user']}")


if __name__ == "__main__":
    main()
