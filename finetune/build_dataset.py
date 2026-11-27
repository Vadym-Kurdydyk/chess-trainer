"""Turn teacher labels into train/validation chat files for fine-tuning.

Usage:
    python -m finetune.build_dataset data/labels/claude.jsonl

Only labels that passed the fact check are used. The split is by game (never the same game
in both sets) so validation measures explaining positions the model has not seen.
"""

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

OUT = Path("data/finetune")


def in_val(game_id: str, val_pct: int) -> bool:
    return int(hashlib.sha1(game_id.encode()).hexdigest(), 16) % 100 < val_pct


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("labels", nargs="+", help="one or more label files from finetune.label")
    ap.add_argument("--val-pct", type=int, default=10)
    args = ap.parse_args()

    rows, problems = [], Counter()
    for path in args.labels:
        for line in open(path, encoding="utf-8"):
            r = json.loads(line)
            if r["problems"]:
                problems.update(p.split(":")[0] for p in r["problems"])
            else:
                rows.append(r)
    if problems:
        print("dropped by fact check:", dict(problems.most_common()))

    OUT.mkdir(parents=True, exist_ok=True)
    counts = Counter()
    with open(OUT / "train.jsonl", "w", encoding="utf-8") as tr, \
         open(OUT / "val.jsonl", "w", encoding="utf-8") as va:
        for r in rows:
            split = "val" if in_val(r["game_id"], args.val_pct) else "train"
            counts[split] += 1
            (va if split == "val" else tr).write(json.dumps({
                "id": r["id"], "facts": r["facts"],
                "messages": [{"role": "system", "content": r["system"]},
                             {"role": "user", "content": r["user"]},
                             {"role": "assistant", "content": r["response"]}],
            }) + "\n")
    print(f"train: {counts['train']}  val: {counts['val']}  -> {OUT}/")


if __name__ == "__main__":
    main()
