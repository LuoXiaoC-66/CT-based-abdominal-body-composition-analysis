# -*- coding: utf-8 -*-
"""开发辅助：核对两个 2D 模型的权重结构是否一致。"""
import time
from pathlib import Path

import torch


ROOT = Path(__file__).resolve().parent.parent
BODY = ROOT / "models" / "Dataset002_Body" / "nnUNetTrainer__nnUNetPlans__2d" / "fold_all" / "checkpoint_final.pth"
MUSCLE = ROOT / "models" / "Dataset001_Musule" / "nnUNetTrainer__nnUNetPlans__2d" / "fold_all" / "checkpoint_final.pth"


def main():
    started = time.time()
    body = torch.load(BODY, map_location="cpu", weights_only=False)
    muscle = torch.load(MUSCLE, map_location="cpu", weights_only=False)
    body_weights = body["network_weights"]
    muscle_weights = muscle["network_weights"]
    print("counts:", len(body_weights), len(muscle_weights))
    print("keys_equal:", list(body_weights) == list(muscle_weights))
    differences = []
    for key in body_weights:
        if key in muscle_weights and body_weights[key].shape != muscle_weights[key].shape:
            differences.append((key, tuple(body_weights[key].shape), tuple(muscle_weights[key].shape)))
    print("shape_differences:", len(differences))
    for item in differences[:10]:
        print(item)
    print("body_init_args:", body.get("init_args"))
    print("muscle_init_args:", muscle.get("init_args"))
    print("seconds:", round(time.time() - started, 1))


if __name__ == "__main__":
    main()
