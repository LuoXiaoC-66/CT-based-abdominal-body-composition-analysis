param(
    [ValidateSet("gpu", "cpu")]
    [string]$Mode = "gpu",
    [string]$Python = "",
    [string]$BuildPython = "",
    [string]$IndexUrl = "https://pypi.tuna.tsinghua.edu.cn/simple",
    [switch]$ConfigureOnFirstUse,
    [switch]$SkipRuntime,
    [switch]$SkipZip,
    [switch]$SkipModelValidation,
    [switch]$RebuildGui
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$Build = Join-Path $Root "build\windows-$Mode"
$PackageName = if ($ConfigureOnFirstUse) {
    "CT身体成分分析系统-首次配置版"
} else {
    "CT身体成分分析系统"
}
$Dist = Join-Path $Root ("dist\" + $PackageName)
$Runtime = Join-Path $Dist "runtime"
$RuntimePython = Join-Path $Runtime "python.exe"
$PyInstaller = ""
$BuildPythonExe = ""
$BuildPythonArgs = @()

function Invoke-Checked([string]$File, [string[]]$Arguments) {
    & $File @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "命令失败（$LASTEXITCODE）：$File $($Arguments -join ' ')"
    }
}

if (-not $Python) {
    foreach ($Candidate in @("D:\Install\Anaconda\python.exe", "python", "py")) {
        try {
            if ($Candidate -eq "py") {
                & py -3.12 -c "import sys" 2>$null
                if ($LASTEXITCODE -eq 0) { $Python = "py -3.12"; break }
                continue
            }
            & $Candidate -c "import sys" 2>$null
            if ($LASTEXITCODE -eq 0) { $Python = $Candidate; break }
        } catch { }
    }
}
if (-not $Python) { throw "未找到可用 Python。请使用 -Python 指定 Python 3.10-3.13。" }

$PythonParts = $Python -split "\s+"
$PythonExe = $PythonParts[0]
$PythonArgs = @()
if ($PythonParts.Count -gt 1) { $PythonArgs = $PythonParts[1..($PythonParts.Count - 1)] }
$PythonVersion = & $PythonExe @PythonArgs -c "import sys; print('%d.%d' % sys.version_info[:2])"
$PythonPrefix = & $PythonExe @PythonArgs -c "import sys; print(sys.prefix)"
if ($PythonVersion -notmatch '^3\.(10|11|12|13)$') {
    throw "构建工具需要 Python 3.10 到 3.13，当前为 $PythonVersion。"
}

$ModelFiles = @(
    "models\Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\plans.json",
    "models\Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\dataset.json",
    "models\Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\fold_all\checkpoint_final.pth",
    "models\Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\plans.json",
    "models\Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\dataset.json",
    "models\Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\fold_all\checkpoint_final.pth"
)
foreach ($RelativePath in $ModelFiles) {
    if (-not (Test-Path (Join-Path $Root $RelativePath) -PathType Leaf)) {
        throw "模型文件缺失：$RelativePath"
    }
}
$ModelProblem = ""
if (-not $SkipModelValidation) {
    $ModelProblem = & $PythonExe @PythonArgs -c "import sys; sys.path.insert(0, r'$Root'); from app.models_config import models_ready; print(models_ready())"
    if ($LASTEXITCODE -ne 0 -or $ModelProblem) {
        throw "内置模型未通过完整性检查，已停止发布：$ModelProblem"
    }
}

New-Item -ItemType Directory -Force -Path $Build, $Dist | Out-Null
$FrozenExe = Join-Path $Dist "CT身体成分分析系统.exe"
$BuildGui = [bool]$RebuildGui -or -not (Test-Path $FrozenExe -PathType Leaf)
if ($BuildGui) {
    Get-ChildItem $Dist -Force | Where-Object { $_.Name -notin @("models", "runtime") } | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Recurse -Force
    }
}
if (-not $BuildPython) { $BuildPython = Join-Path $Build "Scripts\python.exe" }
$BuildPythonParts = $BuildPython -split "\s+"
$BuildPythonExe = $BuildPythonParts[0]
if ($BuildPythonParts.Count -gt 1) { $BuildPythonArgs = $BuildPythonParts[1..($BuildPythonParts.Count - 1)] }
if (-not (Test-Path $BuildPythonExe)) {
    Invoke-Checked $PythonExe ($PythonArgs + @("-m", "venv", $Build))
    Invoke-Checked $BuildPythonExe @("-m", "pip", "install", "--upgrade", "pip")
}
& $BuildPythonExe -c "import PySide6, PyInstaller, numpy, pandas, openpyxl, SimpleITK, pydicom" 2>$null
if ($LASTEXITCODE -ne 0) {
    Invoke-Checked $BuildPythonExe @("-m", "pip", "install", "--index-url", $IndexUrl, "--timeout", "120", "--retries", "5", "pyinstaller", "PySide6==6.9.2", "numpy", "pandas", "openpyxl", "SimpleITK", "pydicom")
}
& $BuildPythonExe -c "import PySide6, PyInstaller, numpy, pandas, openpyxl, SimpleITK, pydicom" 2>$null
if ($LASTEXITCODE -ne 0) { throw "BuildPython 必须预装 PyInstaller、PySide6、numpy、pandas、openpyxl、SimpleITK 和 pydicom。" }
$PyInstaller = Join-Path (Split-Path $BuildPythonExe -Parent) "pyinstaller.exe"
if (-not (Test-Path $PyInstaller)) { throw "PyInstaller 安装失败：$PyInstaller" }

$Entry = Join-Path $Root "main.py"
$InferenceApp = Join-Path $Build "inference_app"
$InferenceFiles = @(
    "__init__.py",
    "constants.py",
    "models_config.py",
    "nnunet_infer_script.py",
    "nrrd_io.py",
    "segmentation.py"
)
# Prepare the small child-process source bundle before PyInstaller reads it.
if (Test-Path -LiteralPath $InferenceApp) {
    Remove-Item -LiteralPath $InferenceApp -Recurse -Force
}
New-Item -ItemType Directory -Force -Path $InferenceApp | Out-Null
foreach ($File in $InferenceFiles) {
    Copy-Item -LiteralPath (Join-Path $Root "app\$File") -Destination $InferenceApp -Force
}
if ($BuildGui) {
    Invoke-Checked $BuildPythonExe ($BuildPythonArgs + @("-m", "PyInstaller") + @(
    "--noconfirm", "--clean", "--windowed", "--onedir", "--contents-directory", ".",
    "--name", "CT身体成分分析系统",
    "--distpath", $Dist,
    "--workpath", (Join-Path $Build "pyinstaller-work"),
    "--specpath", $Build,
    "--add-data", "$InferenceApp;app",
    "--collect-binaries", "SimpleITK",
    "--exclude-module", "PySide6.QtWebEngineCore",
    "--exclude-module", "PySide6.QtWebEngineWidgets",
    "--exclude-module", "PySide6.QtPdf",
    "--exclude-module", "PySide6.QtPdfWidgets",
    "--exclude-module", "PyQt5",
    "--exclude-module", "PyQt6",
    "--exclude-module", "tkinter",
    "--exclude-module", "IPython",
    "--exclude-module", "pytest",
    "--exclude-module", "sphinx",
    "--exclude-module", "dask",
    "--exclude-module", "matplotlib",
    "--exclude-module", "pyarrow",
    "--exclude-module", "numba",
    "--exclude-module", "IPython",
    "--exclude-module", "pytest",
    "--exclude-module", "tables",
    "--exclude-module", "sqlalchemy",
    "--exclude-module", "bokeh",
    "--exclude-module", "plotly",
    "--exclude-module", "panel",
    "--exclude-module", "jupyter",
    "--exclude-module", "notebook",
    "--exclude-module", "scikit_image",
    "--exclude-module", "skimage",
    "--exclude-module", "sklearn",
    "--exclude-module", "pandas.tests",
    "--exclude-module", "pandas.io.formats.style",
    "--exclude-module", "pandas.io.clipboard",
    "--collect-submodules", "pydicom.pixels",
    "--hidden-import", "openpyxl",
    "--hidden-import", "ssl",
    "--hidden-import", "_ssl",
    "--hidden-import", "_hashlib",
    "--hidden-import", "pydicom",
    "--hidden-import", "pydicom.pixels",
    $Entry
    ))

    $NestedDist = Join-Path $Dist "CT身体成分分析系统"
    if (Test-Path $NestedDist) {
        Get-ChildItem $NestedDist -Force | ForEach-Object {
            Move-Item -LiteralPath $_.FullName -Destination $Dist -Force
        }
        Remove-Item -LiteralPath $NestedDist -Force
    }
}

$CondaDllDir = Join-Path $PythonPrefix "Library\bin"
foreach ($DllName in @("libbz2.dll", "libmpdec-4.dll", "libexpat.dll", "libssl-3-x64.dll", "ffi.dll", "sqlite3.dll")) {
    $DllPath = Join-Path $CondaDllDir $DllName
    if (Test-Path $DllPath -PathType Leaf) {
        Copy-Item -LiteralPath $DllPath -Destination $Dist -Force
    }
}

$PackageModels = Join-Path $Dist "models"
if (Test-Path $PackageModels) { Remove-Item -LiteralPath $PackageModels -Recurse -Force }
$RequiredModelFiles = @(
    "Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\plans.json",
    "Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\dataset.json",
    "Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\dataset_fingerprint.json",
    "Dataset002_Body\nnUNetTrainer__nnUNetPlans__2d\fold_all\checkpoint_final.pth",
    "Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\plans.json",
    "Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\dataset.json",
    "Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\dataset_fingerprint.json",
    "Dataset001_Musule\nnUNetTrainer__nnUNetPlans__2d\fold_all\checkpoint_final.pth"
)
foreach ($RelativeModelPath in $RequiredModelFiles) {
    $SourceModelFile = Join-Path $Root ("models\" + $RelativeModelPath)
    $PackageModelFile = Join-Path $PackageModels $RelativeModelPath
    $PackageModelParent = Split-Path -Parent $PackageModelFile
    New-Item -ItemType Directory -Force -Path $PackageModelParent | Out-Null
    Copy-Item -LiteralPath $SourceModelFile -Destination $PackageModelFile -Force
}
Copy-Item (Join-Path $Root "LICENSE") (Join-Path $Dist "LICENSE") -Force
Copy-Item (Join-Path $Root "启动软件.bat") (Join-Path $Dist "启动软件.bat") -Force

$Exe = Join-Path $Dist "CT身体成分分析系统.exe"
if (-not (Test-Path $Exe -PathType Leaf)) { throw "主程序构建失败：$Exe" }

if (-not [bool]$SkipRuntime -and -not [bool]$ConfigureOnFirstUse) {
    if (Test-Path $Runtime) { Remove-Item -LiteralPath $Runtime -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $Runtime | Out-Null
    $PythonZip = Join-Path $Build "python-3.13.9-embed-amd64.zip"
    if (-not (Test-Path $PythonZip)) {
        Invoke-WebRequest "https://registry.npmmirror.com/-/binary/python/3.13.9/python-3.13.9-embed-amd64.zip" -OutFile $PythonZip
    }
    Expand-Archive -LiteralPath $PythonZip -DestinationPath $Runtime -Force
    $Pth = Get-ChildItem $Runtime -Filter "python*._pth" | Select-Object -First 1
    if (-not $Pth) { throw "Python embeddable runtime 缺少 _pth 文件。" }
    Add-Content -LiteralPath $Pth.FullName -Value "Lib\site-packages`nimport site" -Encoding Ascii
    New-Item -ItemType Directory -Force -Path (Join-Path $Runtime "Lib\site-packages") | Out-Null
    Invoke-WebRequest "https://bootstrap.pypa.io/get-pip.py" -OutFile (Join-Path $Build "get-pip.py")
    Invoke-Checked $RuntimePython @((Join-Path $Build "get-pip.py"))
    $RuntimeArgs = @("-m", "pip", "install", "--upgrade", "pip")
    Invoke-Checked $RuntimePython $RuntimeArgs

    $Cpu = $Mode -eq "cpu"
    if (-not $Cpu) {
        $Nvidia = Get-Command nvidia-smi -ErrorAction SilentlyContinue
        if (-not $Nvidia) {
            Write-Warning "构建机未发现 nvidia-smi，自动将推理运行时构建为 CPU 版。"
            $Cpu = $true
        } else {
            & $Nvidia.Source 2>$null | Out-Null
            if ($LASTEXITCODE -ne 0) {
                Write-Warning "构建机 NVIDIA 驱动不可用，自动将推理运行时构建为 CPU 版。"
                $Cpu = $true
            }
        }
    }

    if ($Cpu) {
        Invoke-Checked $RuntimePython @("-m", "pip", "install", "--timeout", "120", "--retries", "5", "--index-url", "https://download.pytorch.org/whl/cpu", "torch==2.13.0")
    } else {
        Invoke-Checked $RuntimePython @("-m", "pip", "install", "--timeout", "120", "--retries", "5", "--index-url", "https://download.pytorch.org/whl/cu126", "--extra-index-url", "https://pypi.org/simple", "torch==2.13.0")
    }
    Invoke-Checked $RuntimePython @("-m", "pip", "install", "--no-deps", "--index-url", $IndexUrl, "nnunetv2==2.8.1")
    Invoke-Checked $RuntimePython @("-m", "pip", "install", "--no-deps", "--index-url", $IndexUrl, "--timeout", "120", "--retries", "5", "acvl-utils==0.2.6", "dynamic-network-architectures==0.4.4", "tqdm", "scipy", "batchgenerators", "numpy", "scikit-learn", "scikit-image", "SimpleITK", "pandas", "graphviz", "tifffile", "requests", "nibabel", "matplotlib", "seaborn", "imagecodecs", "yacs", "batchgeneratorsv2", "einops", "blosc2", "torchvision==0.28.0", "connected-components-3d", "pillow", "threadpoolctl", "httpx", "msgpack", "ndindex", "pydantic", "rich", "timm==1.0.22", "contourpy", "cycler", "fonttools", "kiwisolver", "packaging", "pyparsing", "python-dateutil", "tzdata", "certifi", "charset-normalizer", "idna", "imageio", "lazy-loader", "joblib", "narwhals", "colorama", "pyyaml", "anyio", "httpcore", "cloudpickle", "annotated-types", "pydantic-core", "typing-inspection", "markdown-it-py", "pygments", "huggingface-hub", "safetensors", "h11", "click", "hf-xet", "httpx2", "mdurl", "httpcore2", "truststore", "pydicom")
    Invoke-Checked $RuntimePython @("-m", "pip", "check")
    Invoke-Checked $RuntimePython @("-c", "import torch, torchvision, nnunetv2, scipy, SimpleITK, tifffile, pydicom; print('torch', torch.__version__); print('torchvision', torchvision.__version__); print('pydicom', pydicom.__version__); print('CUDA available:', torch.cuda.is_available())")
}

if ([bool]$ConfigureOnFirstUse -and (Test-Path $Runtime)) {
    throw "首次配置版目录中意外存在 runtime：$Runtime。请使用独立的首次配置版输出目录。"
}
if (-not [bool]$SkipRuntime -and -not [bool]$ConfigureOnFirstUse -and -not (Test-Path $RuntimePython -PathType Leaf)) {
    throw "推理运行时缺失：$RuntimePython。使用 -SkipRuntime 只构建 GUI，不会生成完整发布包。"
}

$Launcher = Join-Path $Dist "启动软件.bat"
@'
@echo off
cd /d "%~dp0"
start "" "%~dp0CT身体成分分析系统.exe"
'@ | Set-Content -LiteralPath $Launcher -Encoding Ascii

if (-not [bool]$SkipZip) {
    $Zip = Join-Path $Root ("dist\" + $PackageName + "-Windows-x64.zip")
    if (Test-Path $Zip) { Remove-Item -LiteralPath $Zip -Force }
    Compress-Archive -Path (Join-Path $Dist "*") -DestinationPath $Zip -CompressionLevel Fastest
    Get-Item -LiteralPath $Zip -Stream Zone.Identifier -ErrorAction SilentlyContinue | Remove-Item -ErrorAction SilentlyContinue
    Write-Host "发布包：$Zip"
}
Write-Host "发布目录：$Dist"
if ([bool]$ConfigureOnFirstUse) {
    Write-Host "推理运行时：首次点击“配置环境”时下载并安装到用户 LocalAppData"
} else {
    Write-Host "推理运行时：$RuntimePython"
}
