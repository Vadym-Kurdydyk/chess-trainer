"""Build LLM prompts that explain a player's moves, from engine facts + player profile.

Usage:
    python explain.py <game id or URL>                    # prompts for the player's 3 worst moves
    python explain.py <game> --ply 23                     # one move
    python explain.py <game> --ollama qwen3:4b            # send to a local Ollama model
    python explain.py --dataset data/prompts.jsonl twizie # every mistake in every game -> JSONL
                                                          # (to label with a teacher model for fine-tuning)
"""

import argparse
import json

import requests

import db
from facts import base_time_of, move_facts, resolve_game
from profile_player import load_or_build, opening_family, summary_text

SYSTEM_PROMPT = """You are a friendly chess coach reviewing a student's own game.
You are given verified facts from Stockfish and a board analyzer, plus a profile of the student.

Rules:
- Use ONLY the facts given. Never invent moves, variations, threats or evaluations.
- Explain in plain language why the played move was bad (or good) and what the better idea was.
- Mention concrete moves from the given lines in SAN when they help.
- If the mistake matches one of the student's recurring patterns, point that out briefly.
- Pitch it at the student's rating: simple concepts for beginners, no engine jargon.
- 2-4 sentences. No headings, no lists."""


def game_context(game: dict) -> str:
    me = game["player_color"]
    opp = "black" if me == "white" else "white"
    return (f"{game['time_class']} game ({game['time_control']}), student played {me} "
            f"rated {game[f'{me}_elo']} vs {game[opp]} rated {game[f'{opp}_elo']}. "
            f"Opening: {opening_family(game['opening'])}. Result: {game['result']}.")


def build_prompt(game: dict, move_row: dict, profile_text: str) -> dict:
    facts = move_facts(move_row, base_time_of(game))
    user = (f"STUDENT PROFILE\n{profile_text}\n\n"
            f"GAME\n{game_context(game)}\n\n"
            f"MOVE FACTS\n{json.dumps(facts, indent=1)}\n\n"
            f"Explain the move {facts['move']} to the student.")
    return {"id": f"{game['id']}:{move_row['ply']}", "system": SYSTEM_PROMPT, "user": user,
            "facts": facts}


def ask_ollama(model: str, prompt: dict, host: str = "http://localhost:11434") -> str:
    r = requests.post(f"{host}/api/chat", timeout=300, json={
        "model": model,
        "stream": False,
        "messages": [{"role": "system", "content": prompt["system"]},
                     {"role": "user", "content": prompt["user"]}],
        "options": {"temperature": 0.3},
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
    profile_text = summary_text(load_or_build(conn, username))
    games = {g["id"]: dict(g) for g in conn.execute(
        "SELECT * FROM games WHERE username=? AND analyzed_depth IS NOT NULL", (username.lower(),))}
    n = 0
    with open(path, "w", encoding="utf-8") as f:
        for m in conn.execute(
                f"SELECT m.* FROM moves m JOIN games g ON g.id=m.game_id WHERE g.username=? "
                f"AND m.color=g.player_color AND m.classification IN ({','.join('?' * len(classes))}) "
                f"ORDER BY g.end_time, m.ply", (username.lower(), *classes)):
            p = build_prompt(games[m["game_id"]], dict(m), profile_text)
            f.write(json.dumps({"id": p["id"], "system": p["system"], "user": p["user"]}) + "\n")
            n += 1
    print(f"wrote {n} prompts to {path}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("game", nargs="?", help="game id or chess.com URL")
    ap.add_argument("--ply", type=int)
    ap.add_argument("--top", type=int, default=3, help="how many of the worst moves to explain")
    ap.add_argument("--ollama", metavar="MODEL", help="send prompts to this local Ollama model")
    ap.add_argument("--dataset", nargs=2, metavar=("OUT.jsonl", "USERNAME"),
                    help="export prompts for all of a player's errors")
    ap.add_argument("--min-class", default="mistake", choices=("inaccuracy", "mistake", "blunder"))
    ap.add_argument("--db", default=db.DEFAULT_DB)
    args = ap.parse_args()

    conn = db.connect(args.db)
    if args.dataset:
        export_dataset(conn, args.dataset[1], args.dataset[0], args.min_class)
        return
    if not args.game:
        ap.error("give a game id/URL, or use --dataset")

    game = resolve_game(conn, args.game)
    if game["analyzed_depth"] is None:
        raise SystemExit("game not analyzed yet; run analyze_games.py first")
    profile_text = summary_text(load_or_build(conn, game["username"]))
    for m in player_moves(conn, game["id"], game["player_color"], args.ply, args.top):
        prompt = build_prompt(game, m, profile_text)
        print("=" * 80)
        if args.ollama:
            print(f"{prompt['facts']['move']} ({m['classification']})\n")
            print(ask_ollama(args.ollama, prompt))
        else:
            print(f"[system]\n{prompt['system']}\n\n[user]\n{prompt['user']}")


if __name__ == "__main__":
    main()
