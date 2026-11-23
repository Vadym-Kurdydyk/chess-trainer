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
