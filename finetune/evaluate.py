"""Compare models on held-out positions: how often their explanations pass the fact check.

Usage:
    python -m finetune.evaluate qwen3.5:4b chess-coach          # base vs fine-tuned
    python -m finetune.evaluate chess-coach --limit 30 --show 3

Uses data/finetune/val.jsonl (games never seen in training). Prints the pass rate and the
most common problems for each model, and writes all answers to data/finetune/eval_<model>.jsonl.
"""

import argparse
import json
import re
import time
from collections import Counter
from pathlib import Path

import requests

from finetune.check import check


def ask(model: str, system: str, user: str) -> str:
    r = requests.post("http://localhost:11434/api/chat", timeout=600, json={
        "model": model, "stream": False, "think": False,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "options": {"temperature": 0.3, "num_ctx": 4096},
    })
    r.raise_for_status()
    return r.json()["message"]["content"].strip()


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("models", nargs="+", help="Ollama model names")
    ap.add_argument("--data", default="data/finetune/val.jsonl")
    ap.add_argument("--limit", type=int)
    ap.add_argument("--show", type=int, default=0, help="print this many example answers")
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.data, encoding="utf-8")][:args.limit]
    print(f"{len(rows)} held-out positions\n")
    for model in args.models:
        problems, passed, out = Counter(), 0, []
        start = time.time()
        for r in rows:
            system, user = r["messages"][0]["content"], r["messages"][1]["content"]
            answer = ask(model, system, user)
            found = check(answer, user, r["facts"])
            passed += not found
            problems.update(p.split(":")[0] for p in found)
            out.append({"id": r["id"], "answer": answer, "problems": found,
                        "reference": r["messages"][2]["content"]})
        path = Path(f"data/finetune/eval_{re.sub(r'[^A-Za-z0-9.-]+', '_', model)}.jsonl")
        path.write_text("".join(json.dumps(o) + "\n" for o in out), encoding="utf-8")
        print(f"== {model}: {passed}/{len(rows)} pass fact check "
              f"({100 * passed / len(rows):.0f}%), {(time.time() - start) / len(rows):.1f}s each")
        for p, n in problems.most_common():
            print(f"   {n:3d}  {p}")
        for o in out[:args.show]:
            print(f"\n   [{o['id']}] {o['answer']}\n   problems: {o['problems'] or 'none'}")
        print()


if __name__ == "__main__":
    main()
