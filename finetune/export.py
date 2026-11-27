"""Merge the trained LoRA adapter into Qwen3.5-4B and register it with Ollama.

Usage (training venv, from the project root):
    .venv-train/Scripts/python -m finetune.export                 # -> ollama model "chess-coach"
    python explain.py <game> --ollama chess-coach

Steps:
1. merge the adapter into the bf16 base weights on the CPU (~9 GB RAM) -> data/models/<name>/
2. convert to a q8_0 GGUF with llama.cpp's convert_hf_to_gguf.py (~4.5 GB, fits 8 GB VRAM)
3. `ollama create` from the GGUF, using Ollama's built-in qwen3.5 prompt renderer/parser

Why GGUF: on Windows, Ollama can only import (and quantize) safetensors through its MLX
runtime, which isn't available there; GGUF runs on the same llama.cpp engine as the stock
qwen3.5:4b. One-time setup of the converter:
    git clone --depth 1 https://github.com/ggml-org/llama.cpp data/tools/llama.cpp
    .venv-train/Scripts/pip install ./data/tools/llama.cpp/gguf-py
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import torch
from huggingface_hub import snapshot_download
from peft import PeftModel
from transformers import AutoModelForImageTextToText

from finetune.train import BASE

OLLAMA = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
MODELFILE = """FROM {gguf}
RENDERER qwen3.5
PARSER qwen3.5
PARAMETER temperature 0.3
PARAMETER top_p 0.9
PARAMETER num_ctx 4096
"""


def merge(adapter: str, out: Path) -> None:
    print("merging adapter into base weights (CPU)...")
    base = AutoModelForImageTextToText.from_pretrained(BASE, dtype=torch.bfloat16,
                                                       device_map={"": "cpu"})
    model = PeftModel.from_pretrained(base, adapter).merge_and_unload()
    model.save_pretrained(out, safe_serialization=True)
    # tokenizer / processor / chat template files exactly as shipped with the base model
    snap = Path(snapshot_download(BASE, allow_patterns=["*.json", "*.jinja", "*.txt"]))
    for f in snap.iterdir():
        if f.suffix in (".jinja", ".txt") or (f.suffix == ".json" and not f.name.startswith("model.")
                                              and f.name != "config.json"):
            shutil.copy(f, out / f.name)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--adapter", default="data/finetune/adapter")
    ap.add_argument("--merged", default="data/models/chess-coach")
    ap.add_argument("--name", default="chess-coach")
    ap.add_argument("--outtype", default="q8_0", help="GGUF type from the converter: q8_0, bf16, f16")
    ap.add_argument("--llama-cpp", default="data/tools/llama.cpp", help="llama.cpp checkout")
    ap.add_argument("--skip-merge", action="store_true", help="reuse an existing merged folder")
    args = ap.parse_args()

    converter = Path(args.llama_cpp) / "convert_hf_to_gguf.py"
    if not converter.exists():
        raise SystemExit(f"llama.cpp converter not found at {converter}; see the setup in "
                         f"`python -m finetune.export --help` / this file's docstring")

    merged = Path(args.merged).resolve()
    if not args.skip_merge:
        merge(args.adapter, merged)

    gguf = merged / f"{args.name}-{args.outtype}.gguf"
    print(f"converting to {gguf.name}...")
    subprocess.run([sys.executable, str(converter), str(merged), "--outtype", args.outtype,
                    "--outfile", str(gguf)], check=True)

    (merged / "Modelfile").write_text(MODELFILE.format(gguf=gguf.as_posix()))
    exe = str(OLLAMA) if OLLAMA.exists() else "ollama"
    print(f"creating ollama model '{args.name}'...")
    subprocess.run([exe, "create", args.name, "-f", str(merged / "Modelfile")], check=True)
    print(f"done: python explain.py <game> --ollama {args.name}")


if __name__ == "__main__":
    main()
