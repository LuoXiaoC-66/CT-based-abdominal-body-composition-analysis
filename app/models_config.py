# -*- coding: utf-8 -*-
"""固定使用的两个 2D 模型配置（本版本不提供模型选择 / 切换）。

2D 专用版直接固定使用：
  ① 身体成分-2D：内脏脂肪、皮下脂肪、骨骼、骨骼肌、肌间脂肪
  ② 肌肉群-2D：腰大肌、腹直肌、腰方肌、竖脊肌
不再读取 models.json，也不提供“添加 / 修改模型”的功能。
"""
import json
from pathlib import Path
from typing import Dict, List

from .constants import APP_DIR

CHECKPOINT = "checkpoint_final.pth"
FOLDS = ["all"]

BODY_MODEL: dict = {
    "id": "body",
    "name": "整体组织",
    "model_folder": str(APP_DIR / "models" / "Dataset002_Body" / "nnUNetTrainer__nnUNetPlans__2d"),
    "checkpoint": CHECKPOINT,
    "folds": list(FOLDS),
    "device": "auto",
    "labels": {1: "内脏脂肪", 2: "皮下脂肪", 3: "骨骼", 4: "骨骼肌", 5: "肌间脂肪"},
}

MUSCLE_MODEL: dict = {
    "id": "muscle",
    "name": "细分肌群",
    "model_folder": str(APP_DIR / "models" / "Dataset001_Musule" / "nnUNetTrainer__nnUNetPlans__2d"),
    "checkpoint": CHECKPOINT,
    "folds": list(FOLDS),
    "device": "auto",
    "labels": {1: "腰大肌", 2: "腹直肌", 3: "腰方肌", 4: "竖脊肌"},
}

# 顺序固定：先“身体成分”，后“肌肉群”
MODELS: List[dict] = [BODY_MODEL, MUSCLE_MODEL]


def model_problem(model: dict) -> str:
    """检查某个固定模型的文件是否齐全；返回空串表示可用。"""
    folder = Path(model["model_folder"])
    if not folder.is_dir():
        return f"未找到模型文件夹：{folder}"

    for json_name in ("plans.json", "dataset.json", "dataset_fingerprint.json"):
        json_path = folder / json_name
        if not json_path.is_file():
            return f"模型文件夹缺少 {json_name}：{folder}"
        try:
            json.loads(json_path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError) as e:
            return f"{json_name} 已损坏或不是有效 JSON：{json_path}（{e}）"

    weight = folder / "fold_all" / model["checkpoint"]
    if not weight.exists():
        return f"未找到模型权重文件：{weight}"
    try:
        with weight.open("rb") as f:
            header = f.read(4)
    except OSError as e:
        return f"无法读取模型权重文件：{weight}（{e}）"
    # torch.save 新格式为 ZIP（PK...），旧格式为 pickle（80...）
    if not (header.startswith(b"PK") or header.startswith(b"\x80")):
        return f"模型权重文件已损坏或格式不正确：{weight}"
    return ""


def models_ready() -> str:
    """检查两个固定模型是否都可用；返回空串表示正常。"""
    for model in MODELS:
        problem = model_problem(model)
        if problem:
            return problem
    return ""


def region_names(model: dict) -> Dict[int, str]:
    """返回模型的 {标签值: 区域名称}。"""
    return dict(model.get("labels") or {})
