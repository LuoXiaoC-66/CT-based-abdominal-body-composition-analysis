# -*- coding: utf-8 -*-
"""双模型真实推理冒烟测试。

用法：
    python tools/inference_smoke_2d.py

模型资源不完整时默认拒绝运行。开发阶段若只想验证“连续运行两个模型”的
流程，可使用 --body-as-muscle（第二个模型临时复用身体成分模型）：
    python tools/inference_smoke_2d.py --body-as-muscle
"""
import argparse
import copy
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--body-as-muscle", action="store_true")
    parser.add_argument("--input", default=str(ROOT / "sample_data" / "images"))
    args = parser.parse_args()

    from app.models_config import BODY_MODEL, MUSCLE_MODEL, model_problem
    from app.segmentation import predict_two_models

    body_problem = model_problem(BODY_MODEL)
    if body_problem:
        raise SystemExit(f"身体成分模型不可用：{body_problem}")
    muscle_model = copy.deepcopy(MUSCLE_MODEL)
    if args.body_as_muscle:
        muscle_model = copy.deepcopy(BODY_MODEL)
        muscle_model["name"] = "肌肉群流程测试（复用身体成分权重）"
    else:
        muscle_problem = model_problem(muscle_model)
        if muscle_problem:
            raise SystemExit(
                f"肌肉群模型不可用：{muscle_problem}\n"
                "如仅需验证双模型连续推理流程，可加 --body-as-muscle。")

    output_root = Path(tempfile.mkdtemp(prefix="autoseg_2d_inference_"))
    body_out = output_root / "body"
    muscle_out = output_root / "muscle"
    try:
        result = predict_two_models(
            args.input,
            body_out,
            muscle_out,
            BODY_MODEL,
            muscle_model,
            device="auto",
            overwrite=True,
            progress_cb=lambda i, n, msg: print(f"[{i}/{n}] {msg}", flush=True),
            log_cb=lambda msg: print(msg, flush=True),
        )
        body_files = sorted(body_out.glob("*.nrrd"))
        muscle_files = sorted(muscle_out.glob("*.nrrd"))
        print("result:", result)
        print("body outputs:", [p.name for p in body_files])
        print("muscle outputs:", [p.name for p in muscle_files])
        if not body_files or not muscle_files:
            raise SystemExit("推理流程未在两个输出目录生成结果")
    finally:
        shutil.rmtree(output_root, ignore_errors=True)


if __name__ == "__main__":
    main()
