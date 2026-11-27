"""Have a strong "teacher" model write explanations for the exported prompts.

Usage (from the project root):
    python explain.py --dataset data/prompts.jsonl twizie       # 1. export prompts
    python -m finetune.label data/prompts.jsonl --teacher claude   # 2a. Claude (needs ANTHROPIC_API_KEY)
    python -m finetune.label data/prompts.jsonl --teacher ollama:qwen3.5:9b  # 2b. free, local, weaker

Writes data/labels/<teacher>.jsonl: one line per prompt with the response and the fact-check
result. Rerunning skips prompts that are already labelled, so it can be stopped any time.
"""

import argparse
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from finetune.check import check

CLAUDE_MODEL = "claude-opus-5-5"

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

    def ask(system: str, user: str) -> str:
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

    def ask(system: str, user: str) -> str:
        r = requests.post("http://localhost:11434/api/chat", timeout=600, json={
            "model": model, "stream": False, "think": False,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.3, "num_ctx": 4096},
        })
        r.raise_for_status()
        return r.json()["message"]["content"].strip()

    return ask


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("prompts", help="JSONL from explain.py --dataset")
    ap.add_argument("--teacher", default="claude", help="'claude' or 'ollama:<model>'")
    ap.add_argument("--out", help="default: data/labels/<teacher>.jsonl")
    ap.add_argument("--limit", type=int, help="label at most this many new prompts")
    ap.add_argument("--workers", type=int, default=4)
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
    passed = failed = 0
    with out.open("a", encoding="utf-8") as f, ThreadPoolExecutor(args.workers) as pool:
        futs = {pool.submit(ask, p["system"] + "\n" + TEACHER_NOTES, p["user"]): p for p in todo}
        for i, fut in enumerate(as_completed(futs), 1):
            p = futs[fut]
            try:
                response = fut.result()
            except Exception as e:  # keep going; failed prompts are retried on the next run
                print(f"  {p['id']}: {e!r}")
                continue
            problems = check(response, p["user"], p["facts"])
            passed += not problems
            failed += bool(problems)
            with lock:
                f.write(json.dumps({**p, "response": response, "teacher": args.teacher,
                                    "problems": problems}) + "\n")
                f.flush()
            if i % 25 == 0 or i == len(todo):
                print(f"  [{i}/{len(todo)}] {passed} pass fact-check, {failed} flagged")
    print(f"labels in {out}")


if __name__ == "__main__":
    main()
