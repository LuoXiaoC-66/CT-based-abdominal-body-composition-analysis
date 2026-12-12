# CT 身体成分分析系统（2D 专用版）

面向临床科研的腹部 CT 身体成分自动分割与统计软件。软件固定使用两个经过验证的 **nnU-Net V2 2D 模型**，用户无需选择或切换模型：

- **身体成分-2D**：内脏脂肪、皮下脂肪、骨骼、骨骼肌、肌间脂肪
- **肌肉群-2D**：腰大肌、腹直肌、腰方肌、竖脊肌

软件将 DICOM 转换、批量分割、体积与平均 CT 值统计整合为三个流程，适合非计算机专业人员使用。

## 下载 Windows 版

从 [GitHub Releases](https://github.com/LuoXiaoC-66/CT-based-abdominal-body-composition-analysis/releases)
下载 `CT身体成分分析系统-v2.2.0-Windows-x64-首次配置版.zip`。完整解压后双击
`CT身体成分分析系统.exe` 即可启动。首次分割时软件会先搜索本机已有的 nnUNet/PyTorch
环境，并验证 GPU 算子；发现可用环境就直接复用，只有找不到可用环境时才联网安装。

> 本目录是 `AI-2D` 专用版本。原版多模型软件位于同级的 `AI` 目录。

## 主要功能

1. **① 图像转换与定位**
   - 递归识别包含 DICOM 的病例文件夹，自动定位其上一级序列目录
   - 支持单期相和多期相 DICOM；多期相病例自动使用第一期（平扫）
   - 轴位、冠状位、矢状位三视图浏览，可设置导出层面范围
   - 自动按 `Patient_XXX_0000.nrrd` 命名，已有同名文件时自动续号
   - 支持删除当前病例、导出后自动移除已导出的病例

2. **② 自动分割（固定双 2D 模型）**
   - 只需选择：病例 NRRD 输入文件夹、身体成分输出文件夹、肌肉群输出文件夹
   - 一键依次运行两个 2D 模型，批量处理全部病例
   - 两个输出文件夹中分别保存同名的 `.nrrd` 分割结果
   - 用户可点击“配置环境”，软件会检测显卡并安装匹配的 PyTorch/CUDA 环境
   - 已配置环境保存在用户目录，后续启动自动复用
   - GPU 内核不兼容时自动尝试其他可用 GPU 环境，最后回退 CPU
   - CPU 模式会提示预计耗时较长
   - 支持停止任务，停止过程不会阻塞界面

3. **③ 数据计算**
   - 选择病例图像、身体成分分割、肌肉群分割三个文件夹
   - 自动匹配同名病例，计算 9 个分割区域的统计指标
   - 指标包括：体素数、体积（mm³/cm³）、平均 CT 值、标准差、最小/最大 CT 值
   - 导出 Excel，包含：
     - 说明工作表
     - 9 个区域工作表
     - `汇总_体积(cm³)`
     - `汇总_平均CT(HU)`

## 软件截图

| 主菜单 | 图像转换与定位 |
|---|---|
| ![主菜单](docs/screenshots/0_主菜单.png) | ![图像转换](docs/screenshots/1_图像转换与定位.png) |

| 自动分割（双模型） | 数据计算（双模型） |
|---|---|
| ![自动分割](docs/screenshots/2_自动分割.png) | ![数据计算](docs/screenshots/3_数据计算.png) |

## 使用流程

### 第一步：图像转换与定位

1. 点击“添加数据文件夹”，选择 DICOM 病例文件夹或包含多个病例的父文件夹。
2. 在轴位、冠状位或矢状位图像中定位需要纳入的腹部范围。
3. 设置起始/结束层面，选择 NRRD 输出文件夹。
4. 点击“导出当前病例”或“导出全部病例”。

### 第二步：自动分割

1. 选择第一步得到的 NRRD 文件夹作为“病例图像输入”。
2. 分别选择两个结果文件夹：
   - **身体成分输出**：保存身体成分 2D 模型结果
   - **肌肉群输出**：保存肌肉群 2D 模型结果
3. 点击“开始分割”。软件会自动检测推理环境并依次运行两个模型。
4. 首次使用且本机没有 nnUNet 环境时，按提示点击“自动配置环境”。

> 两个输出文件夹必须不同。程序不会覆盖已有结果，除非勾选“覆盖已有结果”。

### 第三步：数据计算

1. 选择病例图像文件夹、身体成分分割文件夹、肌肉群分割文件夹。
2. 通常将“分割文件后缀”留空；只有结果文件名额外带 `_seg` 等后缀时才填写。
3. 点击“开始计算”，核对表格预览。
4. 点击“导出 Excel”生成完整统计结果。

## 模型目录

两个 2D 模型固定放在以下位置：

```text
models/
├─ Dataset002_Body/
│  └─ nnUNetTrainer__nnUNetPlans__2d/
│     ├─ plans.json
│     ├─ dataset.json
│     ├─ dataset_fingerprint.json
│     └─ fold_all/checkpoint_final.pth
└─ Dataset001_Musule/
   └─ nnUNetTrainer__nnUNetPlans__2d/
      ├─ plans.json
      ├─ dataset.json
      ├─ dataset_fingerprint.json
      └─ fold_all/checkpoint_final.pth
```

本版本不读取 `models.json`，也不提供模型管理、添加模型或模型切换功能。

## 技术信息

- 开发语言：Python 3.13（兼容使用 Python 3.10+ 的开发环境）
- GUI 框架：PySide6
- 医学影像处理：SimpleITK、pydicom
- 数据处理：NumPy、pandas、openpyxl
- 深度学习推理：PyTorch + nnU-Net V2
- 目标平台：Windows 10/11 x64
- 界面二首次使用需要联网安装推理环境；如果检测到已有可用 nnUNet 环境会自动复用

## 源码运行

```powershell
# 建议使用 Python 3.10 或更高版本
pip install -r requirements.txt

# 自动分割需要 nnUNet V2 与 PyTorch；也可以启动软件后在界面二中自动配置
python main.py
```

推荐直接双击 **`启动软件.bat`**。启动脚本会自动选择已安装 PySide6 等界面依赖的
Python 环境；不要直接双击 `main.py`，否则 Windows 可能用错误的系统 Python 打开。

### 在 PyCharm 中开发运行

PyCharm 的项目解释器应选择：

```text
D:\Install\Anaconda\python.exe
```

不要把项目解释器设置为 `.nnunet_env\Scripts\python.exe`。该环境仅供界面②调用
nnUNet 推理，通常不包含 PySide6。若 PyCharm 已打开本项目，修改解释器后请执行
`File → Reload All from Disk`，或关闭并重新打开项目。

本项目已在 `.idea/runConfigurations/main.xml` 中提供名为 `main` 的运行配置，
其解释器固定为上述 Anaconda Python。

## 构建 Windows 便携版

首次配置版内含 GUI 和双 2D 模型，不预装数 GB 的 Python/PyTorch runtime。首次点击
“配置环境”需要联网下载 Python 和适配本机的推理依赖；环境保存在当前用户的
`%LOCALAPPDATA%`，后续启动会复用。发布前需要将完整模型权重放入 `models/`。

在 PowerShell 中运行：

```powershell
# 完整离线版：随包预装 CUDA 12.6 runtime
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode gpu

# 轻量首次配置版：用户点击“配置环境”后再下载适配 runtime
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode gpu -ConfigureOnFirstUse

# 完整 CPU 离线版
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode cpu
```

首次配置版输出为 `dist/CT身体成分分析系统-首次配置版-Windows-x64.zip`。解压后运行
`启动软件.bat`，进入自动分割界面点击“配置环境”。软件会先尝试本机已登记的训练环境；
否则按 NVIDIA compute capability 选择 CUDA 12.6 或 CUDA 13.2 wheel，执行卷积算子验证，
不兼容时再试候选版本，最后安装 CPU 版。GPU 运行时下载量较大，但只需配置一次。
构建会先校验两个模型的 JSON 和 checkpoint；模型损坏时停止发布。

已有但位于软件目录之外的 Python/nnUNet 虚拟环境，可将 `python.exe` 完整路径或环境目录
逐行写入 `%LOCALAPPDATA%\CT身体成分分析系统\python-environments.txt`。软件会验证其中环境，
只有 nnUNet、PyTorch 和实际推理设备检查通过后才会复用；失效路径会被忽略。

若 Windows 显示“Internet 安全设置阻止打开”，这是下载 ZIP 的来源标记，不是软件联网要求。
按[Windows 首次运行说明](docs/windows-first-run.md)解除 ZIP 锁定后重新解压即可。

## 注意事项

- 本软件结果用于科研和辅助分析，不能替代影像科医师的临床判断。
- 请将便携版放在桌面、文档等可写目录，不要放在 `Program Files`。
- 软件目录整体移动后，内置模型和相对路径仍然有效；移动后首次分割可能需要重新检测环境。
- 分割结果文件名与输入 NRRD 文件名保持一致，第三步会按文件名自动匹配病例。
- 若开始分割时提示 `plans.json`、权重文件损坏或格式不正确，请使用训练输出目录中有效的模型文件完整替换对应模型文件夹；软件会阻止使用损坏模型，避免生成错误结果。

## 许可证

本项目使用仓库根目录中的 `LICENSE` 文件所规定的许可证。
