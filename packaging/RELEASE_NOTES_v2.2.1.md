# CT 身体成分分析系统 v2.2.1

修复已有 nnUNet 环境缺少 `pydicom` 时，环境检测通过但开始分割报错
`module 'pydicom' has no attribute 'Dataset'` 的问题。

- 检测环境时验证 `pydicom.Dataset` 和 SimpleITK。
- 已有环境缺少轻量依赖时只补装缺失包，不重新下载 PyTorch 或 Python runtime。
- 推理前继续保留依赖完整性检查。
