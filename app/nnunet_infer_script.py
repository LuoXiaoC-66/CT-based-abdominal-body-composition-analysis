# -*- coding: utf-8 -*-
"""nnUNet 推理子进程脚本（2D 专用版：一次依次运行两个 2D 模型）。

当界面所在的 Python 没有安装 nnunetv2/torch 时，界面会找到可用的 nnUNet 环境
python.exe，并以此脚本作为子进程运行分割。

用法：
    python nnunet_infer_script.py <身体成分模型.json> <肌肉群模型.json> \\
        <输入文件夹> <身体成分输出文件夹> <肌肉群输出文件夹> \\
        [--save-prob] [--overwrite] [--device auto]

stdout 以 JSON Lines 输出：
    {"type":"progress","done":i,"total":n,"message":"..."}
    {"type":"log","message":"..."}
    {"type":"done","count":身体成分例数,"count_muscle":肌肉群例数}
    {"type":"error","message":"..."}
"""
import argparse
import io
import json
import sys
from pathlib import Path

# 强制 UTF-8 输出，避免中文在中文 Windows（GBK）下变成乱码
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8")
    except Exception:
        pass

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False), flush=True)


def run_payload(payload):
    try:
        body_model = payload["body_model"]
        muscle_model = payload["muscle_model"]
        from app.segmentation import predict_two_models

        def progress(i, n, msg):
            emit({"type": "progress", "done": i, "total": n, "message": msg})

        def log(msg):
            emit({"type": "log", "message": msg})

        result = predict_two_models(
            payload["input_dir"],
            payload["output_body"],
            payload["output_muscle"],
            body_model,
            muscle_model,
            device=payload.get("device", "auto"),
            save_probabilities=payload.get("save_probabilities", False),
            overwrite=payload.get("overwrite", False),
            progress_cb=progress,
            log_cb=log,
        )
        emit({"type": "done", "count": result["body"], "count_muscle": result["muscle"]})
    except Exception as e:  # noqa: BLE001
        emit({"type": "error", "message": str(e)})
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("body_model_json")
    parser.add_argument("muscle_model_json")
    parser.add_argument("input_dir")
    parser.add_argument("output_body")
    parser.add_argument("output_muscle")
    parser.add_argument("--save-prob", action="store_true")
    parser.add_argument("--overwrite", action="store_true")
    parser.add_argument("--device", default="auto")
    args = parser.parse_args()
    run_payload({
        "body_model": json.loads(Path(args.body_model_json).read_text(encoding="utf-8")),
        "muscle_model": json.loads(Path(args.muscle_model_json).read_text(encoding="utf-8")),
        "input_dir": args.input_dir,
        "output_body": args.output_body,
        "output_muscle": args.output_muscle,
        "save_probabilities": args.save_prob,
        "overwrite": args.overwrite,
        "device": args.device,
    })


def main_from_stdin():
    """Read UTF-8 inference configuration without Unicode argv paths."""
    payload = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    sys.stdin = io.StringIO("")
    run_payload(payload)


if __name__ == "__main__":
    main()
