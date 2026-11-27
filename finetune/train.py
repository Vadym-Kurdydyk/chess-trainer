"""QLoRA fine-tune of Qwen3.5-4B on the checked teacher explanations (fits an 8 GB GPU).

Usage (training venv, from the project root):
    .venv-train/Scripts/python -m finetune.train
    .venv-train/Scripts/python -m finetune.train --epochs 3 --max-steps 20   # quick smoke test

The base model is loaded in 4-bit; only small LoRA adapters on the text layers are trained
(the vision encoder is untouched). Loss is computed on the assistant's answer only, so the
model learns to write explanations, not to repeat the prompt. Saves the adapter to
data/finetune/adapter/.
"""

import argparse
import json
from pathlib import Path

import torch
import torch.nn.functional as F
from peft import LoraConfig, get_peft_model
from transformers import (AutoModelForImageTextToText, AutoTokenizer, BitsAndBytesConfig,
                          Trainer, TrainingArguments)

BASE = "Qwen/Qwen3.5-4B"
DATA = Path("data/finetune")
# Text-model projections in both the full-attention and the linear-attention layers + MLPs.
LORA_TARGETS = (r"model\.language_model\.layers\.\d+\."
                r"(self_attn\.(q|k|v|o)_proj|linear_attn\.(in_proj_qkv|in_proj_z|out_proj)"
                r"|mlp\.(gate|up|down)_proj)")


def encode(tok, row: dict, max_len: int) -> dict | None:
    """Tokenize one chat example, masking everything but the assistant answer."""
    msgs = row["messages"]
    # Same prompt format Ollama uses with thinking turned off.
    prompt = tok.apply_chat_template(msgs[:-1], tokenize=False, add_generation_prompt=True,
                                     enable_thinking=False)
    answer = msgs[-1]["content"] + "<|im_end|>\n"
    p_ids = tok(prompt, add_special_tokens=False)["input_ids"]
    a_ids = tok(answer, add_special_tokens=False)["input_ids"]
    if len(p_ids) + len(a_ids) > max_len:
        return None
    return {"input_ids": p_ids + a_ids, "labels": [-100] * len(p_ids) + a_ids}


def load_split(tok, name: str, max_len: int) -> list[dict]:
    rows = [json.loads(l) for l in open(DATA / f"{name}.jsonl", encoding="utf-8")]
    enc = [e for e in (encode(tok, r, max_len) for r in rows) if e]
    if len(enc) < len(rows):
        print(f"{name}: skipped {len(rows) - len(enc)} examples longer than {max_len} tokens")
    return enc


class Collator:
    def __init__(self, pad_id: int):
        self.pad_id = pad_id

    def __call__(self, batch: list[dict]) -> dict:
        n = max(len(b["input_ids"]) for b in batch)
        ids = [b["input_ids"] + [self.pad_id] * (n - len(b["input_ids"])) for b in batch]
        labels = [b["labels"] + [-100] * (n - len(b["labels"])) for b in batch]
        mask = [[1] * len(b["input_ids"]) + [0] * (n - len(b["input_ids"])) for b in batch]
        return {"input_ids": torch.tensor(ids), "labels": torch.tensor(labels),
                "attention_mask": torch.tensor(mask)}


class AnswerOnlyTrainer(Trainer):
    """Compute logits only for the answer tokens.

    The vocabulary has ~248k entries, so full logits for a ~1300-token prompt take over a GB.
    The answer sits at the end of each (unpadded, batch-size-1) example, so asking the model
    for the last `keep` positions only gives the same loss at a fraction of the memory.
    """

    def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
        labels = inputs.pop("labels")
        assert labels.shape[0] == 1, "AnswerOnlyTrainer expects batch size 1"
        first = int((labels[0] != -100).nonzero()[0])
        keep = labels.shape[1] - first + 1            # positions first-1 .. end
        out = model(**inputs, logits_to_keep=keep)
        logits = out.logits[:, :-1].float()            # position t predicts token t+1
        target = labels[:, first:]
        loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), target.reshape(-1),
                               ignore_index=-100)
        return (loss, out) if return_outputs else loss


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--grad-accum", type=int, default=8)
    ap.add_argument("--max-len", type=int, default=1792)
    ap.add_argument("--max-steps", type=int, default=-1, help="stop early (smoke tests)")
    ap.add_argument("--out", default=str(DATA / "adapter"))
    args = ap.parse_args()

    tok = AutoTokenizer.from_pretrained(BASE)
    train, val = load_split(tok, "train", args.max_len), load_split(tok, "val", args.max_len)
    print(f"train {len(train)} / val {len(val)} examples")

    model = AutoModelForImageTextToText.from_pretrained(
        BASE,
        quantization_config=BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True,
            bnb_4bit_compute_dtype=torch.bfloat16,
            llm_int8_skip_modules=["lm_head"]),
        dtype=torch.bfloat16,
        device_map={"": 0},
    )
    # Not prepare_model_for_kbit_training(): it upcasts the (huge, tied) embedding/lm_head
    # to fp32, which alone overflows 8 GB. These two steps are all LoRA needs.
    model.config.use_cache = False
    model.enable_input_require_grads()
    model = get_peft_model(model, LoraConfig(
        r=args.rank, lora_alpha=2 * args.rank, lora_dropout=0.05, bias="none",
        target_modules=LORA_TARGETS, task_type="CAUSAL_LM"))
    model.print_trainable_parameters()

    trainer = AnswerOnlyTrainer(
        model=model,
        args=TrainingArguments(
            output_dir=str(DATA / "checkpoints"),
            num_train_epochs=args.epochs,
            max_steps=args.max_steps,
            per_device_train_batch_size=1,
            per_device_eval_batch_size=1,
            gradient_accumulation_steps=args.grad_accum,
            learning_rate=args.lr,
            lr_scheduler_type="cosine",
            warmup_steps=0.05,          # float = fraction of total steps
            optim="paged_adamw_8bit",
            bf16=True,
            gradient_checkpointing=True,
            gradient_checkpointing_kwargs={"use_reentrant": False},
            logging_steps=5,
            eval_strategy="epoch" if args.max_steps < 0 else "no",
            save_strategy="no",
            report_to="none",
            remove_unused_columns=False,
        ),
        train_dataset=train,
        eval_dataset=val or None,
        data_collator=Collator(tok.pad_token_id),
    )
    trainer.train()
    if val:
        print("final eval:", trainer.evaluate())
    model.save_pretrained(args.out)
    tok.save_pretrained(args.out)
    print(f"adapter saved to {args.out}")


if __name__ == "__main__":
    main()
