"""Have a strong "teacher" model write explanations for the exported prompts.

Usage (from the project root):
    python explain.py --dataset data/prompts.jsonl twizie       # 1. export prompts
    python -m finetune.label data/prompts.jsonl --teacher claude   # 2a. Claude (needs ANTHROPIC_API_KEY)
    python -m finetune.label data/prompts.jsonl --teacher ollama:qwen3.5:9b --samples 3  # 2b. free

Writes data/labels/<teacher>.jsonl: one line per prompt with the response and the fact-check
result. With --samples N, an answer that fails the fact check is regenerated (local models at
a higher temperature) up to N times and the first passing one is kept. Rerunning skips
prompts that are already labelled, so it can be stopped any time.
"""

import argparse
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from finetune.check import check

CLAUDE_MODEL = "claude-opus-5-5"
RETRY_TEMPERATURES = (0.3, 0.6, 0.8)   # local teacher: attempt 1, 2, 3+

# Appended to the coaching system prompt for the teacher only: the student model learns the
# behaviour from the examples, it never sees this text.
TEACHER_NOTES = """
You are writing reference answers that a small model will be trained to imitate, so be exact:
- Every move you name must appear in the facts, written exactly as there (SAN).
- If you number a move, use its real move number (e.g. "11...cxb6", "12. Nxd4").
- Say "wins a pawn" for 1 point; only say a piece is won or lost when the facts show 3+ points.
- Mention checkmate, time pressure or a recurring pattern only when the facts state it.
- No evaluation numbers or percentages; describe the position in words.
- Reply with the explanation only."""


def claude_backend():
    import anthropic

    client = anthropic.Anthropic()  # ANTHROPIC_API_KEY / ANTHROPIC_AUTH_TOKEN / `ant auth login`

    def ask(system: str, user: str, attempt: int = 0) -> str:
        # Sampling parameters aren't accepted on this model; retries differ on their own.
        resp = client.beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",          # re-run on a fallback model if a request is declined
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("declined")
        return "".join(b.text for b in resp.content if b.type == "text").strip()

    return ask


def ollama_backend(model: str):
    import requests

    def ask(system: str, user: str, attempt: int = 0) -> str:
        temp = RETRY_TEMPERATURES[min(attempt, len(RETRY_TEMPERATURES) - 1)]
        r = requests.post("http://localhost:11434/api/chat", timeout=600, json={
            "model": model, "stream": False, "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": temp, "num_ctx": 4096},
        })
        r.raise_for_status()
        return r.json()["message"]["content"].strip()

    return ask


def label_one(ask, p: dict, samples: int) -> tuple[str, list[str], int]:
    """Ask the teacher up to `samples` times; return the first answer that passes the check
    (or the last one, with its problems, if none does)."""
    system = p["system"] + "\n" + TEACHER_NOTES
    for attempt in range(samples):
        response = ask(system, p["user"], attempt)
        problems = check(response, p["user"], p["facts"])
        if not problems:
            break
    return response, problems, attempt + 1


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("prompts", help="JSONL from explain.py --dataset")
    ap.add_argument("--teacher", default="claude", help="'claude' or 'ollama:<model>'")
    ap.add_argument("--out", help="default: data/labels/<teacher>.jsonl")
    ap.add_argument("--limit", type=int, help="label at most this many new prompts")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--samples", type=int, default=1,
                    help="regenerate answers that fail the fact check, up to this many tries")
    args = ap.parse_args()

    if args.teacher == "claude":
        ask = claude_backend()
    elif args.teacher.startswith("ollama:"):
        ask = ollama_backend(args.teacher.split(":", 1)[1])
        args.workers = 1          # one local GPU
    else:
        raise SystemExit("--teacher must be 'claude' or 'ollama:<model>'")

    out = Path(args.out or f"data/labels/{re.sub(r'[^A-Za-z0-9.-]+', '_', args.teacher)}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        done = {json.loads(l)["id"] for l in out.open(encoding="utf-8")}
    todo = [p for p in map(json.loads, open(args.prompts, encoding="utf-8")) if p["id"] not in done]
    if args.limit:
        todo = todo[:args.limit]
    print(f"{len(done)} already labelled, {len(todo)} to go with {args.teacher}")

    lock = threading.Lock()
    passed = failed = calls = 0
    start = time.time()
    with out.open("a", encoding="utf-8") as f, ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(label_one, ask, p, args.samples): p for p in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            try:
                response, problems, attempts = fut.result()
            except Exception as e:  # keep going; failed prompts are retried on the next run
                print(f"  {p['id']}: {e!r}")
                continue
            passed += not problems
            failed += bool(problems)
            calls += attempts
            with lock:
                f.write(json.dumps({**p, "response": response, "teacher": args.teacher,
                                    "attempts": attempts, "problems": problems}) + "\n")
                f.flush()
            if i % 10 == 0 or i == len(todo):
                per = (time.time() - start) / i
                print(f"  [{i}/{len(todo)}] {passed} pass, {failed} flagged, "
                      f"{calls / i:.2f} tries each, {per:.1f}s per prompt, "
                      f"~{per * (len(todo) - i) / 60:.0f} min left", flush=True)
    print(f"labels in {out}")


if __name__ == "__main__":
    main()
