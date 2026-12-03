"""Reproducible model provenance: file verification and an independent LoRA-merge check.

Used by ``scripts/build-qari.ps1``. Needs only NumPy (no PyTorch, no peft), so the merge produced
with peft is verified by different code than the code that made it:

* every downloaded file is checked against the SHA-256 (large files) or git blob SHA-1 (small
  files) pinned in ``tools/qari-build/build_manifest.json``;
* the merged checkpoint must equal the official base *byte for byte* in every tensor the adapter
  does not target, and every targeted tensor must equal ``W + (alpha / r) * B @ A`` up to BF16
  rounding.

Command line (run from ``backend/``)::

    python -m app.benchmark.provenance verify-files <manifest> <section> <dir> [--out report.json]
    python -m app.benchmark.provenance verify-merge <base_dir> <adapter_dir> <merged_dir> [--out ...]
    python -m app.benchmark.provenance sha256 <file>...
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

import numpy as np

_DTYPES = {"F32": np.float32, "F16": np.float16, "BF16": np.uint16, "I64": np.int64, "I32": np.int32,
           "U8": np.uint8, "I8": np.int8, "BOOL": np.bool_}


def sha256_file(path: Path, chunk: int = 1 << 22) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def git_blob_sha1(path: Path) -> str:
    data = Path(path).read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def verify_files(entries: list[dict], root: Path) -> list[dict]:
    out = []
    for e in entries:
        p = root / (e.get("path") or e["name"])
        res = {"name": e.get("path") or e["name"], "present": p.is_file()}
        if p.is_file():
            if e.get("size") is not None:
                res["size_ok"] = p.stat().st_size == e["size"]
            if e.get("sha256"):
                res["sha256"] = sha256_file(p)
                res["ok"] = res["sha256"] == e["sha256"]
            else:
                res["git_blob_sha1"] = git_blob_sha1(p)
                res["ok"] = res["git_blob_sha1"] == e["git_blob_sha1"]
            res["ok"] = res["ok"] and res.get("size_ok", True)
        else:
            res["ok"] = False
        out.append(res)
    return out


# -- minimal safetensors reader / writer ---------------------------------------------------------

class SafeTensors:
    """Read-only, memory-mapped access to one .safetensors file."""

    def __init__(self, path: Path):
        self.path = Path(path)
        with open(self.path, "rb") as fh:
            (n,) = struct.unpack("<Q", fh.read(8))
            header = json.loads(fh.read(n))
        self.meta = header.pop("__metadata__", {})
        self.header = header
        self.offset = 8 + n
        self._mm = np.memmap(self.path, dtype=np.uint8, mode="r")

    def names(self) -> list[str]:
        return list(self.header)

    def raw(self, name: str) -> np.ndarray:
        h = self.header[name]
        a, b = h["data_offsets"]
        return self._mm[self.offset + a: self.offset + b]

    def array(self, name: str) -> np.ndarray:
        """Tensor as float32 (BF16/F16/F32) or its native integer type."""
        h = self.header[name]
        dt = _DTYPES[h["dtype"]]
        arr = self.raw(name).view(dt).reshape(h["shape"])
        if h["dtype"] == "BF16":
            return (arr.astype(np.uint32) << 16).view(np.float32)
        if h["dtype"] == "F16":
            return arr.astype(np.float32)
        return arr


def open_checkpoint(directory: Path) -> dict[str, SafeTensors]:
    """tensor name -> file, for a single file or a sharded checkpoint."""
    directory = Path(directory)
    files = sorted(directory.glob("*.safetensors"))
    if not files:
        raise FileNotFoundError(f"No .safetensors files in {directory}")
    out: dict[str, SafeTensors] = {}
    for f in files:
        st = SafeTensors(f)
        for n in st.names():
            out[n] = st
    return out


def to_bf16(a: np.ndarray) -> np.ndarray:
    """float32 -> bfloat16 bit pattern (round to nearest even), as uint16."""
    u = np.ascontiguousarray(a, dtype=np.float32).view(np.uint32)
    rounded = u + 0x7FFF + ((u >> 16) & 1)
    return (rounded >> 16).astype(np.uint16)


def write_safetensors(path: Path, tensors: dict[str, np.ndarray], dtypes: dict[str, str] | None = None) -> None:
    """Small writer for tests and fixtures (F32 / BF16)."""
    dtypes = dtypes or {}
    header, blobs, pos = {}, [], 0
    for name, arr in tensors.items():
        dt = dtypes.get(name, "F32")
        data = to_bf16(arr).tobytes() if dt == "BF16" else np.ascontiguousarray(arr, np.float32).tobytes()
        header[name] = {"dtype": dt, "shape": list(arr.shape), "data_offsets": [pos, pos + len(data)]}
        blobs.append(data)
        pos += len(data)
    h = json.dumps(header).encode()
    h += b" " * (-len(h) % 8)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<Q", len(h)) + h)
        for b in blobs:
            fh.write(b)


# -- merge verification ---------------------------------------------------------------------------

def _module_candidates(adapter_name: str) -> list[str]:
    """'base_model.model.model.language_model.layers.0.mlp.up_proj.lora_A.weight' ->
    possible base tensor names of the weight it modifies."""
    m = adapter_name.split(".lora_")[0]
    for prefix in ("base_model.model.", "base_model."):
        if m.startswith(prefix):
            m = m[len(prefix):]
            break
    cands = [m, f"model.{m}", m.removeprefix("model.")]
    # transformers renamed VL checkpoints (model.language_model / model.visual vs language_model.model / visual)
    cands += [c.replace("language_model.model.", "model.language_model.") for c in cands]
    cands += [c.replace("model.visual.", "visual.") for c in cands] + [c.replace("visual.", "model.visual.", 1) for c in cands]
    seen, out = set(), []
    for c in cands:
        w = c + ".weight"
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def verify_merge(base_dir: Path, adapter_dir: Path, merged_dir: Path, rel_tol: float = 2.0 ** -7) -> dict:
    cfg = json.loads((Path(adapter_dir) / "adapter_config.json").read_text("utf-8"))
    r, alpha = cfg["r"], cfg["lora_alpha"]
    scale = alpha / (r ** 0.5) if cfg.get("use_rslora") else alpha / r
    if cfg.get("use_dora"):
        raise ValueError("DoRA adapters are not supported by this check")
    adapter = SafeTensors(Path(adapter_dir) / "adapter_model.safetensors")
    base = open_checkpoint(base_dir)
    merged = open_checkpoint(merged_dir)
    problems: list[str] = []
    pairs: dict[str, dict] = {}
    for n in adapter.names():
        if ".lora_A." in n:
            pairs.setdefault(n.replace(".lora_A.", ".lora_*."), {})["A"] = n
        elif ".lora_B." in n:
            pairs.setdefault(n.replace(".lora_B.", ".lora_*."), {})["B"] = n
        else:
            problems.append(f"adapter tensor not understood: {n}")
    targets: dict[str, tuple[str, str]] = {}
    for key, ab in pairs.items():
        if "A" not in ab or "B" not in ab:
            problems.append(f"incomplete LoRA pair: {key}")
            continue
        found = [c for c in _module_candidates(ab["A"]) if c in base]
        if len(found) != 1:
            problems.append(f"cannot map {ab['A']} to exactly one base tensor ({found})")
            continue
        targets[found[0]] = (ab["A"], ab["B"])
    if set(base) != set(merged):
        missing, extra = sorted(set(base) - set(merged)), sorted(set(merged) - set(base))
        problems.append(f"tensor names differ: missing {missing[:5]}, extra {extra[:5]}")
    untouched_ok = untouched_bad = 0
    for name in base:
        if name in targets or name not in merged:
            continue
        b, m = base[name], merged[name]
        same = (b.header[name]["dtype"] == m.header[name]["dtype"] and b.header[name]["shape"] == m.header[name]["shape"]
                and np.array_equal(b.raw(name), m.raw(name)))
        if same:
            untouched_ok += 1
        else:
            untouched_bad += 1
            if untouched_bad <= 5:
                problems.append(f"tensor {name} is not targeted by the adapter but differs from the base")
    worst = 0.0
    checked = 0
    min_cos = 1.0
    for name, (a_name, b_name) in targets.items():
        if name not in merged:
            continue
        w = base[name].array(name)
        wm = merged[name].array(name)
        delta_expected = scale * (adapter.array(b_name).astype(np.float32) @ adapter.array(a_name).astype(np.float32))
        if delta_expected.shape != w.shape:
            problems.append(f"{name}: LoRA delta shape {delta_expected.shape} != weight shape {w.shape}")
            continue
        delta_actual = wm - w
        resid = float(np.linalg.norm(delta_actual - delta_expected))
        bound = rel_tol * float(np.linalg.norm(wm)) + 1e-6
        ne = float(np.linalg.norm(delta_expected))
        na = float(np.linalg.norm(delta_actual))
        cos = float((delta_actual.ravel() @ delta_expected.ravel()) / (na * ne)) if na and ne else 0.0
        worst = max(worst, resid / bound)
        min_cos = min(min_cos, cos)
        checked += 1
        if resid > bound:
            problems.append(f"{name}: merged weight differs from base + LoRA delta (residual {resid:.3g} > {bound:.3g})")
        if ne > 0 and na == 0:
            problems.append(f"{name}: targeted by the adapter but unchanged in the merged model")
    return {
        "scale": scale,
        "rank": r,
        "lora_pairs": len(pairs),
        "targeted_tensors": len(targets),
        "targeted_checked": checked,
        "untouched_identical": untouched_ok,
        "untouched_different": untouched_bad,
        "worst_residual_over_bound": round(worst, 4),
        "min_delta_cosine": round(min_cos, 6),
        "problems": problems,
        "passed": not problems and checked == len(pairs) and checked > 0,
    }


def record(manifest_path: Path, arm: str, reports_dir: Path, out_dir: Path, engine_version: str = "") -> dict:
    """Write ``PROVENANCE.json`` for one built model from the step reports of the build."""
    manifest = json.loads(Path(manifest_path).read_text("utf-8"))
    spec = manifest["outputs"][arm]
    reports = {}
    needed = ["inputs-base", "inputs-llama_cpp"] + (["inputs-adapter", "merge"] if arm == "qari" else [])
    for name in needed:
        p = Path(reports_dir) / f"{name}.json"
        reports[name] = json.loads(p.read_text("utf-8")) if p.is_file() else {"passed": False, "missing": True}
    outputs = {}
    for role in ("model", "mmproj"):
        p = Path(out_dir) / spec[role]
        outputs[role] = {"file": spec[role], "size": p.stat().st_size if p.is_file() else None,
                         "sha256": sha256_file(p) if p.is_file() else None}
    freeze = Path(reports_dir) / "pip-freeze.txt"
    doc = {
        "arm": arm,
        "built_from": {
            "base": {k: manifest["base"][k] for k in ("repo", "commit", "license")},
            **({"adapter": {k: manifest["adapter"][k] for k in ("repo", "commit", "license")},
                "declared_base": {k: manifest["declared_base"][k] for k in ("repo", "commit", "weights_identical_to_official")}}
               if arm == "qari" else {}),
            "llama_cpp": {k: manifest["llama_cpp"][k] for k in ("tag", "commit", "license")},
        },
        "quantization": manifest["quantization"],
        "tools": {
            "engine": engine_version,
            "python_packages": freeze.read_text("utf-8").split() if freeze.is_file() else None,
        },
        "checks": {k: {"passed": bool(v.get("passed"))} for k, v in reports.items()},
        "merge_report": reports.get("merge"),
        "outputs": outputs,
    }
    doc["all_checks_passed"] = all(v["passed"] for v in doc["checks"].values()) and all(
        o["sha256"] for o in outputs.values())
    (Path(out_dir) / "PROVENANCE.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False), encoding="utf-8")
    return doc


def _main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.benchmark.provenance")
    sub = ap.add_subparsers(dest="cmd", required=True)
    vf = sub.add_parser("verify-files")
    vf.add_argument("manifest")
    vf.add_argument("section", help="base | adapter | llama_cpp")
    vf.add_argument("directory")
    vf.add_argument("--out")
    vm = sub.add_parser("verify-merge")
    vm.add_argument("base")
    vm.add_argument("adapter")
    vm.add_argument("merged")
    vm.add_argument("--out")
    sh = sub.add_parser("sha256")
    sh.add_argument("files", nargs="+")
    rc = sub.add_parser("record")
    rc.add_argument("manifest")
    rc.add_argument("arm", choices=["qari", "qwen3vl"])
    rc.add_argument("reports")
    rc.add_argument("out_dir")
    rc.add_argument("--engine-version", default="")
    args = ap.parse_args(argv)
    if args.cmd == "record":
        doc = record(Path(args.manifest), args.arm, Path(args.reports), Path(args.out_dir), args.engine_version)
        print(f"record: {'ALL CHECKS PASSED' if doc['all_checks_passed'] else 'CHECKS FAILED'} -> {args.out_dir}")
        return 0 if doc["all_checks_passed"] else 1
    if args.cmd == "sha256":
        print(json.dumps({f: sha256_file(Path(f)) for f in args.files}, indent=1))
        return 0
    if args.cmd == "verify-files":
        manifest = json.loads(Path(args.manifest).read_text("utf-8"))
        res = verify_files(manifest[args.section]["files"], Path(args.directory))
        report = {"section": args.section, "files": res, "passed": all(r["ok"] for r in res)}
    else:
        report = verify_merge(Path(args.base), Path(args.adapter), Path(args.merged))
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
    bad = [r for r in report.get("files", []) if not r["ok"]] or report.get("problems")
    print(f"{args.cmd}: {'PASSED' if report['passed'] else 'FAILED'}" + (f" {bad[:5]}" if bad else ""))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
