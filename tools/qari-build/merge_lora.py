"""Merge the official Qari-OCR 0.4.0 LoRA adapter into the official Qwen3-VL-4B-Instruct weights.

Runs in the isolated build environment (tools/qari-build/.venv, pinned requirements.txt), CPU only.
Loads everything from local, already verified directories; never contacts the network.

    python merge_lora.py --base <dir> --adapter <dir> --out <dir>

The merged checkpoint is saved in BF16 (the base's own dtype). Tokenizer, processor and chat
template are copied from the *base*, so the merged model and the control are prompted identically.
It is verified afterwards by independent NumPy code (app.benchmark.provenance verify-merge).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import torch  # noqa: E402
from peft import PeftModel  # noqa: E402
from transformers import Qwen3VLForConditionalGeneration  # noqa: E402

COPY_FROM_BASE = [
    "chat_template.json", "generation_config.json", "merges.txt", "preprocessor_config.json",
    "tokenizer.json", "tokenizer_config.json", "video_preprocessor_config.json", "vocab.json",
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--adapter", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    base, adapter, out = Path(args.base), Path(args.adapter), Path(args.out)
    torch.manual_seed(0)
    torch.set_num_threads(max(1, (os.cpu_count() or 2) - 2))

    model = Qwen3VLForConditionalGeneration.from_pretrained(
        base, torch_dtype=torch.bfloat16, device_map="cpu", low_cpu_mem_usage=True, local_files_only=True
    )
    cfg = json.loads((adapter / "adapter_config.json").read_text("utf-8"))
    # The adapter names unsloth/Qwen3-VL-4B-Instruct as its base; build_manifest.json records that
    # those weights are byte-identical to the official release loaded here.
    peft_model = PeftModel.from_pretrained(model, adapter, is_trainable=False, local_files_only=True)
    merged = peft_model.merge_and_unload(safe_merge=True)  # safe_merge: fails on NaN/inf
    out.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(out, safe_serialization=True, max_shard_size="5GB")
    for name in COPY_FROM_BASE:
        if (base / name).is_file():
            shutil.copy2(base / name, out / name)
    (out / "MERGE_INFO.json").write_text(json.dumps({
        "base": str(base), "adapter": str(adapter), "lora_r": cfg.get("r"), "lora_alpha": cfg.get("lora_alpha"),
        "use_rslora": cfg.get("use_rslora"), "dtype": "bfloat16", "safe_merge": True,
        "torch": torch.__version__,
    }, indent=1), encoding="utf-8")
    print(f"merged model written to {out}")


if __name__ == "__main__":
    main()
