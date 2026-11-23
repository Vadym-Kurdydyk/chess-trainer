# chess-trainer

Pulls a player's chess.com games into a local database and runs Stockfish over every move.

## Setup

```
pip install -r requirements.txt
```

Put the Stockfish binary at `stockfish/stockfish-windows-x86-64-universal.exe`.

## 1. Fetch games

```
python fetch_games.py <username> [--csv data/<username>_games.csv]
```

Stores every game in `data/chess.db` (SQLite, table `games`). Months that are over are cached,
so rerunning only downloads the current month.

## 2. Analyze move by move

```
python analyze_games.py <username> [--depth 16] [--workers 8] [--limit N] [--reanalyze]
```

Fills the `moves` table: one row per move with clock / time spent, eval before and after
(from the mover's point of view), Stockfish's best move and line, win-% loss, lichess-style
accuracy and a classification (best / good / inaccuracy / mistake / blunder). Each game is
committed when it finishes, so the run can be stopped and resumed.

## 3. Move facts

```
python facts.py <game id or URL> [--ply N] [--all]
```

Turns a move plus Stockfish's lines into verified facts: what the move did, the opponent's
best reply and the material it wins, the better move and its line, and tags such as
`hung_material`, `missed_tactic`, `missed_fork`, `missed_mate`, `allows_fork`, `allows_pin`,
`allows_mate`, `time_pressure`. Everything is read off the engine lines and the board, so the
LLM only has to explain, never calculate.

## 4. Player profile

```
python profile_player.py <username>
```

Writes `data/profiles/<username>.json`: ratings, results by colour, openings and their score,
accuracy and blunder rate by game phase, time management (blunders when low on time, think
time), most common error patterns, castling habits and recent form. Rebuild it after new games.

## 5. LLM prompts

```
python explain.py <game>                         # prompts for the player's 3 worst moves
python explain.py <game> --ollama qwen3:4b       # explain them with a local Ollama model
python explain.py --dataset data/prompts.jsonl <username>   # all mistakes -> JSONL
```

Each prompt contains the coaching rules, the profile summary, the game context and the move
facts. The JSONL export is the starting point for a fine-tuning set: label it with a strong
teacher model, review a sample, then QLoRA-tune Qwen on the pairs.
