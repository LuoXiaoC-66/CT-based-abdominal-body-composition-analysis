# CT 身体成分分析系统

面向临床科研的腹部 CT 身体成分自动分割与定量分析软件。软件固定使用两个
nnU-Net V2 2D 模型，将 DICOM 图像转换、批量分割、体积与平均 CT 值统计整合为
三个独立流程，适合非计算机专业人员使用。

## 下载 Windows 便携版

不想配置 Python 环境的用户，请前往
[Releases](https://github.com/LuoXiaoC-66/CT-based-abdominal-body-composition-analysis/releases)
下载：

```text
CTBodyComposition-v2.2.0-Windows-x64-FirstSetup.zip
```

下载后完整解压，双击
`CT身体成分分析系统.exe` 即可启动。首次分割时软件会先搜索本机已有的 nnUNet/PyTorch
环境，并验证 GPU 算子；发现可用环境就直接复用，只有找不到可用环境时才联网安装。

> 本目录是 `AI-2D` 专用版本。原版多模型软件位于同级的 `AI` 目录。

## 主要功能

### 1. 图像转换与定位

- 导入单个病例文件夹，或批量导入包含多个病例的多层父文件夹
- 自动识别 DICOM 序列；同一序列包含平扫、动脉期和静脉期时，自动使用第一期
- 同步浏览轴位、冠状位和矢状位图像
- 设置腹部研究范围，例如膈顶至耻骨联合下缘
- 支持腹部软组织窗、骨窗、肺窗和自定义窗宽窗位
- 导出为 nnU-Net 输入格式，并自动命名为 `Patient_XXX_0000.nrrd`
- 输出文件夹已有同格式文件时自动续号，避免覆盖
- 支持删除不符合入组标准的病例，以及导出成功后自动从列表移除

### 2. 自动分割

软件固定使用两个 2D 模型，无需选择或切换模型：

| 模型 | 分割区域 |
|---|---|
| 整体组织-2D | 内脏脂肪、皮下脂肪、骨骼、骨骼肌、肌间脂肪 |
| 细分肌群-2D | 腰大肌、腹直肌、腰方肌、竖脊肌 |

操作时只需选择：

1. 病例 NRRD 图像文件夹
2. 整体组织分割结果输出文件夹
3. 细分肌群分割结果输出文件夹

点击“开始分割”后，两个模型会依次处理输入文件夹中的全部病例。软件支持：

- 自动检测已有 nnUNet 运行环境，避免重复安装
- 首次使用自动安装 PyTorch + nnUNet V2
- 自动判断 GPU/CPU，并在 CPU 模式下提示推理时间较长
- 模型文件完整性检查
- 实时进度、运行日志和停止操作

两个输出文件夹必须不同。每个病例会在两个输出文件夹中分别生成一个同名
`.nrrd` 分割文件。

### 3. 数据计算

选择病例图像、整体组织分割结果和细分肌群分割结果三个文件夹后，软件会按文件名
自动匹配病例，并计算以下 9 个区域：

- 整体组织：内脏脂肪、皮下脂肪、骨骼、骨骼肌、肌间脂肪
- 细分肌群：腰大肌、腹直肌、腰方肌、竖脊肌

统计指标包括：

- 体素数
- 体积（mm³、cm³）
- 平均 CT 值（HU）
- 标准差（HU）
- 最小/最大 CT 值（HU）

结果可导出为 Excel。工作簿包含：

- `说明`
- 9 个区域工作表
- `汇总_体积(cm³)`
- `汇总_平均CT(HU)`

## 软件截图

| 主菜单 | 图像转换与定位 |
|---|---|
| ![主菜单](docs/screenshots/0_主菜单.png) | ![图像转换与定位](docs/screenshots/1_图像转换与定位.png) |

| 自动分割 | 数据计算 |
|---|---|
| ![自动分割](docs/screenshots/2_自动分割.png) | ![数据计算](docs/screenshots/3_数据计算.png) |

## 系统要求

- Windows 10/11 64 位
- Python 3.10 或更高版本（源码运行）
- 建议 8 GB 及以上内存
- NVIDIA 显卡可选；有可用 CUDA 环境时可启用 GPU 加速
- 源码运行时如果本机未配置 nnUNet 环境，首次自动安装需要联网

## 获取源码

```powershell
git clone https://github.com/LuoXiaoC-66/CT-based-abdominal-body-composition-analysis.git
cd CT-based-abdominal-body-composition-analysis
```

当前仓库默认分支为 `main`，完整代码位于 `master` 分支：

```powershell
git checkout master
```

## 安装依赖

```powershell
pip install -r requirements.txt
```

严格来说，界面运行只需要 PySide6、NumPy、pandas、openpyxl、SimpleITK 和
pydicom。nnUNet V2 与 PyTorch 仅在自动分割时需要，可由软件界面自动配置。

## 模型文件

由于模型权重体积较大，源码仓库不包含 `models/` 目录。运行自动分割前，请将两个
2D 模型放到以下位置：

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

注意目录名 `Dataset001_Musule` 沿用训练工程的原始拼写，请勿自行改名。

软件启动分割前会检查 JSON 文件和 PyTorch 权重格式。如果提示模型损坏，请使用
训练输出目录或其他独立备份中的有效文件完整替换。

## 启动软件

在 Windows 上推荐双击：

```text
启动软件.bat
```

启动脚本会自动选择已安装界面依赖的 Python 环境；也可以直接运行：

```powershell
python main.py
```

如果在 PyCharm 中开发，请确保项目解释器安装过 `requirements.txt` 中的依赖。
不要将项目解释器设置为仅用于 nnUNet 的 `.nnunet_env`，除非该环境中同样安装了
PySide6。自动分割子进程会自行检测并使用 nnUNet 环境。

## 使用流程

### 第一步：图像转换与定位

1. 点击“添加数据文件夹”或“批量添加”导入 DICOM。
2. 在轴位、冠状位或矢状位图像中定位研究范围。
3. 设置起始与结束层面，选择“仅导出选定层面范围”。
4. 选择 NRRD 输出文件夹。
5. 点击“导出当前病例”或“导出全部病例”。

### 第二步：自动分割

1. 选择第一步得到的病例 NRRD 文件夹。
2. 分别选择整体组织和细分肌群的输出文件夹。
3. 点击“开始分割”。
4. 软件先检测本机已有的 nnUNet/PyTorch 环境；没有可用环境时才配置运行环境。
5. 分割完成后，两个输出文件夹中应分别包含与输入病例同名的 `.nrrd` 文件。

### 第三步：数据计算

1. 选择病例图像文件夹。
2. 选择整体组织分割文件夹。
3. 选择细分肌群分割文件夹。
4. “分割文件后缀”通常留空；只有文件额外带 `_seg` 等后缀时才填写。
5. 点击“开始计算”，核对结果预览。
6. 点击“导出 Excel”保存完整统计结果。

## 项目结构

```text
.
├─ app/                         # DICOM/NRRD、分割、统计和环境配置
├─ ui/                          # PySide6 界面
├─ docs/screenshots/            # README 截图
├─ sample_data/                 # 示例 DICOM、图像和分割结果
├─ tests/                       # 冒烟测试和截图渲染脚本
├─ tools/                       # 示例数据及模型/推理检查工具
├─ packaging/                   # Windows 发布包构建与发布脚本
├─ main.py                      # 程序入口
├─ requirements.txt
├─ start.bat
└─ 启动软件.bat
```

## 构建 Windows 便携版

建议在独立 Python 环境中执行：

首次配置版内含 GUI 和双 2D 模型，不预装数 GB 的 Python/PyTorch runtime。打开自动分割界面时，
软件会先查找并验证本机已有环境；只有找不到可用环境时，用户点击“配置环境”才会联网安装。
环境保存在当前用户的 `%LOCALAPPDATA%`，后续启动会复用。发布前需要将完整模型权重放入 `models/`。

在 PowerShell 中运行：

```powershell
# 完整离线版：随包预装 CUDA 12.6 runtime
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode gpu

# 轻量首次配置版：用户点击“配置环境”后再下载适配 runtime
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode gpu -ConfigureOnFirstUse

# 完整 CPU 离线版
powershell -ExecutionPolicy Bypass -File .\build_windows.ps1 -Mode cpu
```

首次配置版输出为 `dist/CT身体成分分析系统-首次配置版-Windows-x64.zip`。完整解压后运行
`CT身体成分分析系统.exe`。打开自动分割界面时，软件会先尝试本机已有的推理环境；
否则按 NVIDIA compute capability 选择 CUDA 12.6 或 CUDA 13.2 wheel，执行卷积算子验证，
不兼容时再试候选版本，最后安装 CPU 版。GPU 运行时下载量较大，但只需配置一次。
构建会先校验两个模型的 JSON 和 checkpoint；模型损坏时停止发布。

已有但位于软件目录之外的 Python/nnUNet 虚拟环境，可将 `python.exe` 完整路径或环境目录
逐行写入 `%LOCALAPPDATA%\CT身体成分分析系统\python-environments.txt`。软件会验证其中环境，
只有 nnUNet、PyTorch 和实际推理设备检查通过后才会复用；失效路径会被忽略。

若 Windows 显示“Internet 安全设置阻止打开”，这是下载 ZIP 的来源标记，不是软件联网要求。
按[Windows 首次运行说明](docs/windows-first-run.md)解除 ZIP 锁定后重新解压即可。

制作 Release 附件时，使用 ASCII 文件名并附上校验文件：

```powershell
$releaseZip = "dist/CTBodyComposition-v2.2.0-Windows-x64-FirstSetup.zip"
Copy-Item "dist/CT身体成分分析系统-首次配置版-Windows-x64.zip" $releaseZip -Force
(Get-FileHash -Algorithm SHA256 $releaseZip).Hash.ToLowerInvariant() |
  Set-Content "$releaseZip.sha256" -Encoding ascii
```

构建完成后，可发布到 GitHub Releases。先安装 `packaging/requirements-build.txt` 中的工具，
再执行：

```powershell
python packaging/publish_release.py --tag v2.2.0 `
  --title "CT 身体成分分析系统 v2.2.0 - Windows x64 首次配置版" `
  --notes packaging/RELEASE_NOTES_v2.2.0.md `
  $releaseZip `
  "$releaseZip.sha256"
```

## 常见问题

### 提示 `No module named 'PySide6'`

当前 Python 解释器没有安装界面依赖。请切换到已执行
`pip install -r requirements.txt` 的环境，或在当前环境重新安装依赖。

### 提示找不到模型

确认 `models/Dataset002_Body` 和 `models/Dataset001_Musule` 的目录层级及文件与
上文一致。源码仓库不包含模型权重。

### 提示使用 CPU

便携版优先检测并复用本机已有的可用 GPU 环境。若无可用环境且配置失败，请查看运行日志。

### 多期相病例如何处理

对于平扫、动脉期和静脉期存储在同一个 DICOM 序列中的情况，软件自动使用按顺序
排列的第一期，即平扫期。

### 中文路径是否支持

支持。软件会在需要时使用 ASCII 临时目录与 nnUNet 交换文件，再将结果写回用户选择
的中文路径。

## 免责声明

本软件基于深度学习模型，结果仅供科研和辅助分析参考，不能替代影像科医师的临床
判断或正式诊断。

## 开源许可证

本项目采用 [Apache License 2.0](LICENSE)。
