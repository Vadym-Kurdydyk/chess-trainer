# chess-trainer

Pulls a player's online games into a local database and runs Stockfish over every move.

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
python explain.py <game> --ollama                # explain them with local Qwen (qwen3.5:4b)
python explain.py --dataset data/prompts.jsonl <username>   # all mistakes -> JSONL
```

Each prompt contains the coaching rules, the profile summary, the game context and the move
facts written out as plain sentences (whose pieces, exact material, whether a line mates), which
keeps a small model from misreading raw numbers. The JSONL export is the starting point for a fine-tuning set: label it with a strong
teacher model, review a sample, then QLoRA-tune Qwen on the pairs.

### Local model setup

```
winget install Ollama.Ollama
ollama pull qwen3.5:4b
```

`qwen3.5:4b` (3.3 GB) runs fully on an 8 GB GPU at ~3 s per explanation. Thinking mode is turned
off in the request since all the chess work is precomputed.

## 6. Fine-tuning pipeline (`finetune/`)

Teaches Qwen to explain moves in the coach's style without inventing chess facts.

```
python explain.py --dataset data/prompts.jsonl <username>          # 1. prompts + facts
python -m finetune.label data/prompts.jsonl --teacher claude      # 2. teacher answers
#    free: --teacher ollama:qwen3.5:9b --samples 3   (~6 s per prompt on 8 GB)
python -m finetune.build_dataset data/labels/claude.jsonl         # 3. checked train/val split
.venv-train/Scripts/python -m finetune.train                      # 4. QLoRA on Qwen3.5-4B
.venv-train/Scripts/python -m finetune.export                     # 5. merge -> ollama "chess-coach"
python -m finetune.evaluate qwen3.5:4b chess-coach                # 6. base vs fine-tuned
```

- **`check.py`** – rule-based fact check of an explanation against its facts: unknown moves,
  wrong move numbers, "wins a piece" without the material, made-up mates / time trouble /
  recurring patterns, raw eval numbers, rambling (brackets, self-corrections, >100 words), length. Filters teacher labels and scores models.
- **`label.py`** – teacher answers. `--teacher claude` uses the Anthropic API (set
  `ANTHROPIC_API_KEY`); `--teacher ollama:<model>` uses a local model for free; `qwen3.5:9b` fits 8 GB fully on the GPU.
  `--samples 3` regenerates answers that fail the fact check (up to 3 tries).
  Resumable; each label is stored with its fact-check result.
- **`build_dataset.py`** – keeps only labels that pass the check, splits train/val by game.
- **`train.py`** – 4-bit QLoRA (rank 16) on the text layers of Qwen3.5-4B, loss on the answer
  only. Fits in 8 GB of VRAM.
- **`export.py`** – merges the adapter on the CPU, converts it to a q8_0 GGUF with llama.cpp's
  converter and imports it into Ollama as `chess-coach`, usable with
  `python explain.py <game> --ollama chess-coach`. (On Windows, Ollama can't import
  safetensors without its MLX runtime, hence the GGUF step.) One-time converter setup:
  `git clone --depth 1 https://github.com/ggml-org/llama.cpp data/tools/llama.cpp` and
  `.venv-train/Scripts/pip install ./data/tools/llama.cpp/gguf-py`.
- **`evaluate.py`** – fact-check pass rate of each model on held-out games.

Training setup: `python -m venv --system-site-packages .venv-train` (reuses the CUDA PyTorch
install), then `.venv-train/Scripts/pip install -r requirements-train.txt`.

## 7. Web UI (Java / Spring Boot, `web/`)

A small local website to browse analysed games: the list with results and accuracy, and per
game a board, the engine verdict for every move and the coach's explanation.

```
python explain.py --recent 20 <username> --ollama --store   # write explanations to the DB
cd web
.\mvnw.cmd spring-boot:run                                    # http://localhost:8080
```

Needs Java 17+ (Temurin 21). Spring Boot 3.5 reads `data/chess.db` with JdbcTemplate and serves
`/api/stats`, `/api/games`, `/api/games/{id}` to two plain HTML/JS pages. See `web/LEARN.md`
for a 3-day walkthrough of the code.
