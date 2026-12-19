# -*- coding: utf-8 -*-
"""nnUNet 运行环境检测与自动配置。

软件本身（界面）运行的 Python 里不一定安装了 nnunetv2 / torch（它们体积大、
通常只在训练环境里有）。本模块提供：
- 判断当前 Python 是否可直接运行 nnUNet；
- 扫描本机常见 conda 环境，找出装有 nnunetv2 + torch 的 python.exe；
- 找不到时，**自动创建虚拟环境并安装 nnunetv2 + torch**（一键配置，医生无需动手）。
  pip 默认使用国内镜像源（清华 TUNA），失败自动回退官方源，网络更稳定。
"""
import os
import json
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from collections import deque
from pathlib import Path

from .constants import APP_DIR

try:
    import ssl as _ssl  # noqa: F401
except Exception:  # noqa: BLE001
    _ssl = None

_TORCH_DEVICE_PROBE = (
    "import torch; import torch.nn.functional as F; "
    "mode='CPU'; "
    "\nif torch.cuda.is_available():\n"
    " try:\n"
    "  m=torch.nn.Conv2d(1,2,3,padding=1).cuda()\n"
    "  x=torch.randn((1,1,16,16),device='cuda')\n"
    "  x=F.leaky_relu(m(x)); x=F.interpolate(x,scale_factor=2,mode='bilinear',align_corners=False)\n"
    "  _=torch.softmax(x,dim=1); torch.cuda.synchronize(); mode='GPU'\n"
    " except Exception:\n"
    "  mode='CPU'\n"
    "  try: torch.cuda.empty_cache()\n"
    "  except Exception: pass\n"
    "print(mode)"
)
_CHECK_CODE = "import nnunetv2; " + _TORCH_DEVICE_PROBE

# ANSI 终端颜色/控制码（tqdm、颜色库可能混进 stdout）
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")

# nvidia-smi 里的 CUDA 版本：旧驱动为 "CUDA Version: 11.6"，新驱动为 "CUDA UMD Version: 13.3"
_CUDA_VERSION_RE = re.compile(r"CUDA\s+(?:UMD\s+)?Version:\s*(\d+)\.(\d+)")


def _extract_device_mode(stdout: str) -> str:
    """从子进程 stdout 中提取 'GPU' / 'CPU'（忽略 ANSI 控制码与其他输出）。"""
    clean = _ANSI_RE.sub("", stdout or "")
    for line in reversed(clean.splitlines()):
        line = line.strip()
        if line in ("GPU", "CPU"):
            return line
    return "CPU"

# First-time setup installs a private runtime per Windows user. Older packages
# may still carry a runtime next to the executable; keep it discoverable.
_LOCAL_APP_DATA = os.environ.get("LOCALAPPDATA", "").strip()
APP_DATA_DIR = Path(_LOCAL_APP_DATA or Path.home() / "AppData" / "Local") / "CT身体成分分析系统"
RUNTIME_DIR = APP_DATA_DIR / "runtime"
RUNTIME_PYTHON = RUNTIME_DIR / "python.exe"
LEGACY_RUNTIME_PYTHON = APP_DIR / "runtime" / "python.exe"
EXTERNAL_PYTHONS_FILE = APP_DATA_DIR / "python-environments.txt"
PYTHON_EMBED_VERSION = "3.13.9"
PYTHON_EMBED_URLS = (
    "https://www.python.org/ftp/python/3.13.9/python-3.13.9-embed-amd64.zip",
    "https://registry.npmmirror.com/-/binary/python/3.13.9/python-3.13.9-embed-amd64.zip",
)
GET_PIP_URL = "https://bootstrap.pypa.io/get-pip.py"
TORCH_VERSION = "2.14.1"
TORCHVISION_VERSION = "0.29.1"
NNUNET_VERSION = "2.8.1"

_PREFERRED_MINORS = (12, 11, 10, 9)      # 优先使用这些 Python 版本创建环境
_DISCOVERY_CACHE = None
_DISCOVERY_CACHE_TIME = 0.0

# pip 镜像源（可通过环境变量 AUTOSEG_PIP_INDEX 覆盖；留空则用官方源）
PIP_MIRROR = os.environ.get("AUTOSEG_PIP_INDEX", "https://pypi.tuna.tsinghua.edu.cn/simple").strip()
# PyTorch CPU 版索引（官方 + 清华镜像）
TORCH_CPU_INDEXES = [
    "https://download.pytorch.org/whl/cpu",
    "https://mirrors.tuna.tsinghua.edu.cn/pytorch-wheels/cpu",
]
# PyTorch GPU 版索引：必须用 PyTorch 官方 CUDA 源（PyPI/普通镜像上的 torch 是 CPU 版）
TORCH_GPU_INDEXES = [
    "https://download.pytorch.org/whl/cu126",
    "https://mirrors.aliyun.com/pytorch-wheels/cu126/",
]


def _flags():
    if os.name == "nt":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def current_python_has_nnunet() -> bool:
    """当前 Python 进程是否已安装 nnunetv2 和 torch。"""
    try:
        import torch  # noqa: F401
        import nnunetv2  # noqa: F401
        return True
    except Exception:
        return False


def _candidate_pythons(discover=True) -> list:
    """返回本机候选 python.exe 路径：
    打包自带运行时优先，其次软件目录附近已配置的 .nnunet_env（venv 形式的 nnUNet 环境），
    再其次当前 Python 与常见 conda 环境。"""
    global _DISCOVERY_CACHE, _DISCOVERY_CACHE_TIME
    if (discover and _DISCOVERY_CACHE is not None
            and time.monotonic() - _DISCOVERY_CACHE_TIME < 60):
        return list(_DISCOVERY_CACHE)

    candidates = []

    # Users may register an existing venv that is outside the portable app
    # folder (for example, a development or training environment on another drive).
    try:
        for line in EXTERNAL_PYTHONS_FILE.read_text(encoding="utf-8-sig").splitlines():
            value = line.strip().strip('"')
            if not value or value.startswith("#"):
                continue
            py = Path(value)
            if py.is_dir():
                py = py / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if py.is_file() and str(py) not in candidates:
                candidates.append(str(py))
    except OSError:
        pass

    for runtime in (RUNTIME_PYTHON, LEGACY_RUNTIME_PYTHON):
        if runtime.is_file() and str(runtime) not in candidates:
            candidates.append(str(runtime))
    # 软件目录及其 1~2 级父目录下的 .nnunet_env（复用已配置好的环境，避免重复安装）
    try:
        bases = [APP_DIR] + [APP_DIR.parents[i] for i in range(min(2, len(APP_DIR.parents)))]
    except Exception:
        bases = [APP_DIR]
    for base in bases:
        py = base / ".nnunet_env" / "Scripts" / "python.exe"
        if py.is_file() and str(py) not in candidates:
            candidates.append(str(py))
    active_prefix = os.environ.get("CONDA_PREFIX", "").strip()
    if active_prefix:
        py = Path(active_prefix) / "python.exe"
        if py.is_file() and str(py) not in candidates:
            candidates.append(str(py))
    path_python = shutil.which("python")
    if path_python and path_python not in candidates:
        candidates.append(path_python)

    # Conda can enumerate environments installed under arbitrary prefixes.
    if discover:
        conda_commands = []
        if os.environ.get("CONDA_EXE"):
            conda_commands.append(os.environ["CONDA_EXE"])
        conda_on_path = shutil.which("conda")
        if conda_on_path and conda_on_path not in conda_commands:
            conda_commands.append(conda_on_path)
        for root in (Path("C:/ProgramData/Anaconda3"), Path("C:/ProgramData/Miniconda3"),
                     Path("D:/Install/Anaconda"), Path("D:/Install/Miniconda3"),
                     Path.home() / "anaconda3", Path.home() / "miniconda3",
                     Path.home() / "miniforge3", Path.home() / "mambaforge"):
            for relative in (("Scripts/conda.exe",), ("condabin/conda.bat",)):
                command = root.joinpath(*relative)
                if command.is_file() and str(command) not in conda_commands:
                    conda_commands.append(str(command))
        for command in conda_commands:
            try:
                result = subprocess.run(
                    [command, "env", "list", "--json"], capture_output=True,
                    text=True, encoding="utf-8", errors="replace", timeout=12,
                    creationflags=_flags())
                if result.returncode == 0:
                    for prefix in json.loads(result.stdout).get("envs", []):
                        py = Path(prefix) / "python.exe"
                        if py.is_file() and str(py) not in candidates:
                            candidates.append(str(py))
                    break
            except (OSError, ValueError, subprocess.SubprocessError):
                continue

    # Conda also keeps a per-user registry for environments created by older
    # releases or by an installation that is no longer on PATH.
    try:
        registered_envs = Path.home() / ".conda" / "environments.txt"
        for line in registered_envs.read_text(encoding="utf-8").splitlines():
            prefix = line.strip()
            py = Path(prefix) / "python.exe"
            if prefix and py.is_file() and str(py) not in candidates:
                candidates.append(str(py))
    except OSError:
        pass

    candidates.append(sys.executable)
    roots = []
    conda_exe = os.environ.get("CONDA_EXE", "")
    if conda_exe:
        roots.append(Path(conda_exe).resolve().parent.parent)   # conda 根目录
    home_roots = [
        Path.home() / "anaconda3",
        Path.home() / "miniconda3",
        Path.home() / "miniforge3",
        Path.home() / "mambaforge",
        Path.home() / "AppData" / "Local" / "Programs" / "Anaconda3",
        Path.home() / "AppData" / "Local" / "Programs" / "Miniconda3",
        Path("C:/ProgramData/Anaconda3"),
        Path("C:/ProgramData/Miniconda3"),
        Path("D:/Install/Anaconda"),
        Path("D:/Install/Miniconda3"),
    ]
    roots.extend(home_roots)

    seen = set()
    result = []
    for root in roots:
        envs = root / "envs"
        if not envs.is_dir():
            continue
        for env in sorted(envs.iterdir()):
            py = env / "python.exe"
            if py.is_file():
                sp = str(py)
                if sp not in seen:
                    seen.add(sp)
                    result.append(sp)
    candidates.extend(result)

    if discover:
        # Ordinary venvs have no Windows-wide registry. Search fixed local disks
        # to a bounded depth/budget, pruning large OS and package-cache folders.
        candidates.extend(_discover_venv_pythons())
        _DISCOVERY_CACHE = list(dict.fromkeys(candidates))
        _DISCOVERY_CACHE_TIME = time.monotonic()
        return list(_DISCOVERY_CACHE)
    return list(dict.fromkeys(candidates))


def _discover_venv_pythons(
    max_depth=6, max_directories_per_drive=3000, roots=None,
):
    """Find Python venvs on fixed disks without recursively scanning file contents."""
    if os.name != "nt":
        return []
    skip_names = {
        "$recycle.bin", "system volume information", "windows", "program files",
        "program files (x86)", "programdata", "appdata", "node_modules",
        ".git", ".svn", "site-packages", "__pycache__",
    }
    if roots is None:
        roots = []
        for drive in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            root = Path(f"{drive}:/")
            if root.is_dir():
                roots.append(root)
        roots.sort(key=lambda root: root.drive.upper() == "C:")
    discovered = []
    for root in roots:
        visited = 0
        queue = deque([(root, 0)])
        while queue and visited < max_directories_per_drive:
            folder, depth = queue.popleft()
            visited += 1
            try:
                if (folder / "pyvenv.cfg").is_file():
                    py = folder / "Scripts" / "python.exe"
                    site_packages = folder / "Lib" / "site-packages"
                    if (py.is_file() and (site_packages / "torch").is_dir()
                            and (site_packages / "nnunetv2").is_dir()):
                        discovered.append(str(py))
                    continue
                if depth >= max_depth:
                    continue
                with os.scandir(folder) as entries:
                    for entry in entries:
                        if (entry.is_dir(follow_symlinks=False)
                                and entry.name.lower() not in skip_names
                                and not entry.name.startswith("$")):
                            queue.append((Path(entry.path), depth + 1))
            except (OSError, PermissionError):
                continue
    return discovered


def bundled_python() -> str | None:
    """返回随发布包携带且当前系统可用的 nnUNet 运行时。"""
    for runtime in (RUNTIME_PYTHON, LEGACY_RUNTIME_PYTHON):
        if runtime.is_file():
            ok, _mode = check_python(runtime)
            if ok:
                return str(runtime)
    return None


def check_python(python_path, timeout: int = 240):
    """检测某个 python.exe 是否可用 nnUNet。返回 (是否可用, 'GPU'/'CPU')。"""
    py = str(python_path)
    try:
        r = subprocess.run([py, "-c", _CHECK_CODE],
                           capture_output=True, text=True,
                           encoding="utf-8", errors="replace",
                           timeout=timeout, creationflags=_flags())
        if r.returncode == 0:
            return True, _extract_device_mode(r.stdout)
    except Exception:
        pass
    return False, ""


def _runtime_missing_packages(python_path):
    """Return small inference dependencies missing from an otherwise usable env."""
    code = (
        "missing=[]\n"
        "try:\n import pydicom; from pydicom import Dataset\n"
        "except Exception: missing.append('pydicom')\n"
        "try:\n import SimpleITK\n"
        "except Exception: missing.append('SimpleITK')\n"
        "print(' '.join(missing))"
    )
    try:
        result = subprocess.run(
            [str(python_path), "-c", code], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=60, creationflags=_flags())
        if result.returncode != 0:
            return ["pydicom", "SimpleITK"]
        return [item for item in result.stdout.strip().split() if item]
    except Exception:
        return ["pydicom", "SimpleITK"]


def ensure_runtime_dependencies(python_path, log=None, should_stop=None):
    """Repair only missing lightweight inference packages in an existing env."""
    if not Path(python_path).is_file():
        # Test doubles and deferred paths are not real environments yet.
        return True, ""
    missing = _runtime_missing_packages(python_path)
    if not missing:
        return True, ""
    if log:
        log("已有 nnUNet 环境缺少：{}，正在补齐，不会重新安装 PyTorch。".format(
            ", ".join(missing)))
    ok, error = _pip_install(
        str(python_path), missing, log or (lambda _: None), should_stop,
        indexes=[PIP_MIRROR] if PIP_MIRROR else [""])
    if not ok:
        return False, f"补齐推理依赖失败：{error}"
    remaining = _runtime_missing_packages(python_path)
    if remaining:
        return False, "依赖安装后仍缺少：" + ", ".join(remaining)
    return True, ""


def find_python_with_nnunet(timeout: int = 240):
    """扫描本机候选 Python，返回第一个装有 nnUNet 的 (python路径, 'GPU'/'CPU')；找不到返回 None。"""
    # Prefer bundled GPU inference, then any compatible local GPU environment,
    # and finally fall back to CPU so older or unusual GPUs remain usable.
    bundled_runtimes = [str(path) for path in (RUNTIME_PYTHON, LEGACY_RUNTIME_PYTHON)
                        if path.is_file()]
    bundled_cpu = None
    for bundled in bundled_runtimes:
        ok, mode = check_python(bundled, timeout=timeout)
        if ok and mode == "GPU":
            return bundled, mode
        if ok:
            bundled_cpu = bundled_cpu or (bundled, "CPU")
    checked = set()
    def check_candidates(candidates):
        nonlocal bundled_cpu
        for py in candidates:
            normalized = os.path.normcase(os.path.abspath(py))
            if normalized in checked:
                continue
            checked.add(normalized)
            if normalized == os.path.normcase(os.path.abspath(sys.executable)):
                continue                    # 当前进程是否可用已单独判断
            if any(normalized == os.path.normcase(os.path.abspath(bundled))
                   for bundled in bundled_runtimes):
                continue
            ok, mode = check_python(py, timeout=timeout)
            if ok and mode == "GPU":
                return py, mode
            if ok and bundled_cpu is None:
                bundled_cpu = (py, mode)
        return None

    quick_match = check_candidates(_candidate_pythons(discover=False))
    if quick_match:
        return quick_match
    discovered_match = check_candidates(_candidate_pythons())
    if discovered_match:
        return discovered_match
    return bundled_cpu


# ------------------------------------------------------------- 自动配置环境
def _python_version(python_path):
    """返回某个 python 的 (主版本, 次版本)；不可用返回 None。"""
    try:
        r = subprocess.run(
            [str(python_path), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=_flags())
        if r.returncode == 0 and r.stdout.strip():
            major, _, minor = r.stdout.strip().splitlines()[-1].partition(".")
            return int(major), int(minor)
    except Exception:
        pass
    return None


def _py_launcher_python(minor: int):
    """通过 Windows py 启动器查找指定次版本的 python.exe。"""
    try:
        r = subprocess.run(
            ["py", f"-3.{minor}", "-c", "import sys; print(sys.executable)"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=15, creationflags=_flags())
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip().splitlines()[-1]
    except Exception:
        pass
    return None


def find_base_python() -> str:
    """找一个适合安装 nnUNet 环境的基础 Python：打包版优先用自带 runtime，否则找 3.9-3.12。"""
    if RUNTIME_PYTHON.exists():
        return str(RUNTIME_PYTHON)
    current = sys.executable
    cur_ver = sys.version_info[:2]
    if (3, 9) <= cur_ver <= (3, 12):
        return current
    for minor in _PREFERRED_MINORS:
        py = _py_launcher_python(minor)
        if py:
            ver = _python_version(py)
            if ver and (3, 9) <= ver <= (3, 12):
                return py
    for py in _candidate_pythons():
        if os.path.abspath(py) == os.path.abspath(current):
            continue
        ver = _python_version(py)
        if ver and (3, 9) <= ver <= (3, 12):
            return py
    return current


def has_nvidia_gpu() -> bool:
    """简单判断本机是否有 NVIDIA 显卡（用于选择 GPU/CPU 版 PyTorch）。"""
    if os.name != "nt":
        return False
    try:
        r = subprocess.run(["nvidia-smi"], capture_output=True, timeout=10,
                           creationflags=_flags())
        return r.returncode == 0
    except Exception:
        return False


def driver_cuda_version():
    """返回显卡驱动支持的最高 CUDA 版本（如 11.8 / 12.4）；无法获取返回 None。"""
    try:
        r = subprocess.run(["nvidia-smi"], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10,
                           creationflags=_flags())
        if r.returncode != 0:
            return None
        m = _CUDA_VERSION_RE.search(r.stdout)
        if m:
            return float(f"{m.group(1)}.{m.group(2)}")
    except Exception:
        pass
    return None


def nvidia_device_info():
    """Return the first NVIDIA GPU's name, driver, and compute capability."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,compute_cap",
             "--format=csv,noheader"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=10, creationflags=_flags())
        if result.returncode != 0 or not result.stdout.strip():
            return None
        name, driver, capability = [part.strip() for part in result.stdout.splitlines()[0].split(",", 2)]
        return {"name": name, "driver": driver, "compute_capability": float(capability)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def cuda_wheel_plan(device_info):
    """Choose PyTorch CUDA wheels for the detected NVIDIA architecture."""
    capability = (device_info or {}).get("compute_capability")
    if capability is None:
        return ["cu126", "cu132"]
    if capability < 7.5:
        return ["cu126"]
    if capability >= 10.0:
        return ["cu132"]
    return ["cu126", "cu132"]


def _powershell_download(url, destination, log, should_stop=None):
    powershell = shutil.which("powershell.exe") or shutil.which("powershell")
    if not powershell:
        return False, "Windows PowerShell 未找到。"
    log("Python HTTPS handler 不可用，改用 Windows 系统 HTTPS 下载器…")
    env = dict(os.environ)
    env["AUTOSEG_DOWNLOAD_URL"] = url
    env["AUTOSEG_DOWNLOAD_PATH"] = str(destination)
    command = (
        "$ErrorActionPreference='Stop'; "
        "$ProgressPreference='SilentlyContinue'; "
        "Invoke-WebRequest -UseBasicParsing -Uri $env:AUTOSEG_DOWNLOAD_URL "
        "-OutFile $env:AUTOSEG_DOWNLOAD_PATH -TimeoutSec 90"
    )
    try:
        proc = subprocess.Popen(
            [powershell, "-NoProfile", "-NonInteractive", "-Command", command],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_flags(), env=env)
        while proc.poll() is None:
            if should_stop and should_stop():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return False, "已取消"
            time.sleep(0.2)
        if proc.returncode == 0 and Path(destination).is_file():
            return True, ""
        return False, f"PowerShell 下载进程退出码：{proc.returncode}"
    except Exception as error:  # noqa: BLE001
        return False, str(error)


def _download_file(url, destination, log, should_stop=None):
    try:
        if url.lower().startswith("https://"):
            opener = urllib.request.build_opener()
            handler_type = getattr(urllib.request, "HTTPSHandler", None)
            if handler_type is None or not any(
                    isinstance(handler, handler_type) for handler in opener.handlers):
                ok, error = _powershell_download(url, destination, log, should_stop)
                if ok:
                    return True, ""
                if should_stop and should_stop():
                    raise InterruptedError("已取消")
                raise RuntimeError(
                    f"HTTPS handler 不可用；Windows 下载回退失败：{error}")
        request = urllib.request.Request(
            url, headers={"User-Agent": "CT-Body-Composition/2.0"})
        with urllib.request.urlopen(request, timeout=45) as response, \
                Path(destination).open("wb") as output:
            total = int(response.headers.get("Content-Length", "0") or 0)
            received = 0
            next_report = 64 * 1024 * 1024
            while True:
                if should_stop and should_stop():
                    raise InterruptedError("已取消")
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                received += len(chunk)
                if received >= next_report:
                    if total:
                        log(f"下载中：{received / 1024**2:.0f}/{total / 1024**2:.0f} MB")
                    else:
                        log(f"已下载 {received / 1024**2:.0f} MB")
                    next_report = received + 64 * 1024 * 1024
        return True, ""
    except Exception as error:  # noqa: BLE001
        # PyInstaller builds may lack a registered urllib HTTPS handler even
        # when the OpenSSL DLLs are present. Let Windows' TLS stack handle it.
        if (url.lower().startswith("https://")
                and "unknown url type: https" in str(error).lower()):
            ok, fallback_error = _powershell_download(url, destination, log, should_stop)
            if ok:
                return True, ""
            error = RuntimeError(f"{error}; Windows 下载回退失败：{fallback_error}")
        try:
            Path(destination).unlink(missing_ok=True)
        except OSError:
            pass
        return False, str(error)


def _download_first(urls, destination, log, should_stop=None):
    errors = []
    for url in urls:
        if should_stop and should_stop():
            return False, "已取消"
        log(f"正在下载：{url}")
        ok, error = _download_file(url, destination, log, should_stop)
        if ok:
            return True, ""
        errors.append(f"{url}: {error}")
    return False, "\n".join(errors)


def _ensure_embedded_python(log, should_stop=None):
    """Download a private embeddable Python so setup never depends on system Python."""
    if RUNTIME_PYTHON.is_file():
        result = subprocess.run(
            [str(RUNTIME_PYTHON), "-m", "pip", "--version"], capture_output=True,
            timeout=30, creationflags=_flags())
        if result.returncode == 0:
            return True, ""

    APP_DATA_DIR.mkdir(parents=True, exist_ok=True)
    staging_root = Path(tempfile.mkdtemp(prefix="runtime-setup-", dir=APP_DATA_DIR))
    staged_runtime = staging_root / "runtime"
    try:
        python_zip = staging_root / "python-embed.zip"
        ok, error = _download_first(PYTHON_EMBED_URLS, python_zip, log, should_stop)
        if not ok:
            return False, f"下载 Python 运行时失败：{error}"
        log(f"正在解压 Python {PYTHON_EMBED_VERSION}…")
        staged_runtime.mkdir()
        with zipfile.ZipFile(python_zip) as archive:
            archive.extractall(staged_runtime)
        pth_files = list(staged_runtime.glob("python*._pth"))
        if not pth_files:
            return False, "Python 压缩包中缺少 _pth 配置文件。"
        pth = pth_files[0]
        lines = pth.read_text(encoding="ascii").splitlines()
        if "Lib\\site-packages" not in lines:
            lines.append("Lib\\site-packages")
        if "import site" not in lines:
            lines.append("import site")
        pth.write_text("\n".join(lines) + "\n", encoding="ascii")
        (staged_runtime / "Lib" / "site-packages").mkdir(parents=True, exist_ok=True)

        get_pip = staging_root / "get-pip.py"
        ok, error = _download_first([GET_PIP_URL], get_pip, log, should_stop)
        if not ok:
            return False, f"下载 pip 引导程序失败：{error}"
        log("正在初始化 pip…")
        if not _run_cmd([str(staged_runtime / "python.exe"), str(get_pip),
                         "--disable-pip-version-check"], log, should_stop):
            return False, "pip 初始化失败。"

        if RUNTIME_DIR.exists():
            backup = APP_DATA_DIR / f"runtime-incomplete-{int(time.time())}"
            os.replace(RUNTIME_DIR, backup)
        os.replace(staged_runtime, RUNTIME_DIR)
        log(f"Python 已安装到：{RUNTIME_PYTHON}")
        return True, ""
    except InterruptedError:
        return False, "已取消"
    except Exception as error:  # noqa: BLE001
        return False, f"准备 Python 运行时失败：{error}"
    finally:
        shutil.rmtree(staging_root, ignore_errors=True)


def _env_cuda_available(python_path) -> bool:
    """检查某个环境里的 torch 是否真的能使用 GPU。"""
    try:
        r = subprocess.run(
            [str(python_path), "-c", "import torch; print(int(torch.cuda.is_available()))"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=240, creationflags=_flags())
        return r.returncode == 0 and r.stdout.strip().endswith("1")
    except Exception:
        return False


def _env_has_torch(python_path) -> bool:
    """检查某个环境里是否已安装 torch。"""
    try:
        r = subprocess.run([str(python_path), "-c", "import torch"],
                           capture_output=True, timeout=240, creationflags=_flags())
        return r.returncode == 0
    except Exception:
        return False


def _env_torch_status(python_path):
    """检查环境里 torch 的安装与 GPU 情况。

    返回 (是否安装, GPU是否可用, torch版本字符串, torch.version.cuda)。
    torch.version.cuda 非空表示这是 GPU 版构建；为空则是 CPU 版构建。
    """
    code = ("import torch; print(torch.__version__); "
            "print(int(torch.cuda.is_available())); print(torch.version.cuda)")
    try:
        r = subprocess.run([str(python_path), "-c", code],
                           capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=240, creationflags=_flags())
        if r.returncode != 0:
            return False, False, "", None
        lines = [ln.strip() for ln in r.stdout.strip().splitlines() if ln.strip()]
        lines = lines[-3:]                    # 忽略可能混入的警告输出
        if len(lines) < 3:
            return False, False, "", None
        ver, cuda_ok, torch_cuda = lines[0], lines[1] == "1", (lines[2] or None)
        if torch_cuda in ("None", "none"):
            torch_cuda = None
        return True, cuda_ok, ver, torch_cuda
    except Exception:
        return False, False, "", None


def _run_cmd(cmd, log, should_stop, env=None) -> bool:
    """运行命令并实时把输出转发给 log；支持 should_stop 取消。"""
    run_env = None
    if env:
        run_env = dict(os.environ)
        run_env.update(env)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace",
                                creationflags=_flags(), env=run_env)
    except Exception as e:  # noqa: BLE001
        log(f"启动命令失败：{e}")
        return False
    while True:
        if should_stop and should_stop():
            try:
                proc.terminate()
            except Exception:  # noqa: BLE001
                pass
            log("已取消。")
            return False
        line = proc.stdout.readline()
        if line:
            log(line.rstrip())
        elif proc.poll() is not None:
            break
        else:
            time.sleep(0.05)
    return proc.returncode == 0


def _pip_install(py, package_args, log, should_stop, indexes, extra_index=None):
    """按索引列表依次尝试 pip 安装，返回 (是否成功, 错误信息)。"""
    for idx in indexes:
        if should_stop and should_stop():
            return False, "已取消"
        cmd = [py, "-m", "pip", "install", "--no-cache-dir",
               "--timeout", "120", "--retries", "5"]
        if idx:
            cmd += ["-i", idx]
        if extra_index:
            cmd += ["--extra-index-url", extra_index]
        cmd += list(package_args)
        log(f"pip 安装 {' '.join(package_args)}（源：{idx or '默认官方源'}）…")
        if _run_cmd(cmd, log, should_stop):
            return True, ""
    return False, "所有安装源均失败，请检查网络后重试"


def _torch_device_mode(python_path):
    try:
        result = subprocess.run(
            [str(python_path), "-c", _TORCH_DEVICE_PROBE],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=300, creationflags=_flags())
        if result.returncode == 0:
            return _extract_device_mode(result.stdout)
    except Exception:
        pass
    return ""


def _remove_installed_torch(py, log, should_stop):
    code = (
        "import importlib.metadata as m; "
        "print(' '.join(d.metadata.get('Name','') for d in m.distributions() "
        "if d.metadata.get('Name','').lower().startswith('nvidia-') "
        "or d.metadata.get('Name','').lower() in ('torch','torchvision')))"
    )
    try:
        result = subprocess.run([str(py), "-c", code], capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=60,
                                creationflags=_flags())
        packages = result.stdout.split() if result.returncode == 0 else []
    except Exception:
        packages = []
    if packages:
        _run_cmd([str(py), "-m", "pip", "uninstall", "-y", *packages], log, should_stop)


def setup_nnunet_env(log_cb=None, should_stop=None):
    """Bootstrap a private Python and install the best working GPU runtime."""
    log_lines = deque(maxlen=30)

    def log(msg):
        log_lines.append(msg)
        if log_cb:
            log_cb(msg)

    def fail(msg):
        tail = "\n".join(list(log_lines)[-12:])
        return False, "", f"{msg}\n\n最近日志：\n{tail}"

    device_info = nvidia_device_info()
    has_gpu = bool(device_info) or has_nvidia_gpu()
    if device_info:
        log("检测到 NVIDIA 显卡：{}（SM {}，驱动 {}）。".format(
            device_info["name"], device_info["compute_capability"], device_info["driver"]))
    elif has_gpu:
        log("检测到 NVIDIA 显卡，但无法读取 compute capability，将逐个验证 CUDA 运行时。")

    # Reuse a GPU-ready training environment. If only a CPU environment exists
    # on a computer with NVIDIA hardware, configure a private GPU runtime instead.
    existing = find_python_with_nnunet()
    if existing and (existing[1] == "GPU" or not has_gpu):
        py, mode = existing
        deps_ok, deps_error = ensure_runtime_dependencies(py, log, should_stop)
        if not deps_ok:
            return fail(deps_error)
        log(f"检测到本机已有可用的 nnUNet 环境：{py}（{mode}）")
        log("无需安装，将直接使用该环境。")
        return True, py, ""
    if should_stop and should_stop():
        return False, "", "已取消"
    log("正在准备软件专用 Python；无需安装系统级 Python。")
    ok, error = _ensure_embedded_python(log, should_stop)
    if not ok:
        return fail(error)
    py = str(RUNTIME_PYTHON)

    gpu_ready = False
    if has_gpu:
        for variant in cuda_wheel_plan(device_info):
            if should_stop and should_stop():
                return False, "", "已取消"
            index = f"https://download.pytorch.org/whl/{variant}"
            log(f"正在安装 PyTorch {TORCH_VERSION}（{variant}）并验证本机 GPU…")
            _remove_installed_torch(py, log, should_stop)
            ok, error = _pip_install(
                py, [f"torch=={TORCH_VERSION}", f"torchvision=={TORCHVISION_VERSION}"],
                log, should_stop, indexes=[index])
            if ok:
                mode = _torch_device_mode(py)
                if mode == "GPU":
                    log(f"GPU 算子验证成功，将使用 {variant} 运行时。")
                    gpu_ready = True
                    break
                log(f"{variant} 安装完成，但 GPU 算子验证失败；继续尝试其他适配版本。")
            else:
                log(f"{variant} 安装失败：{error}")

    if not gpu_ready:
        _remove_installed_torch(py, log, should_stop)
        log("正在安装 CPU 版 PyTorch 作为可用运行环境…")
        ok, error = _pip_install(
            py, [f"torch=={TORCH_VERSION}", f"torchvision=={TORCHVISION_VERSION}"],
            log, should_stop, indexes=["https://download.pytorch.org/whl/cpu"])
        if not ok:
            return fail(f"PyTorch 安装失败：{error}")

    log(f"正在安装 nnUNet {NNUNET_VERSION}、SimpleITK 和 pydicom…")
    ok, error = _pip_install(
        py, [f"nnunetv2=={NNUNET_VERSION}", "SimpleITK", "pydicom"],
        log, should_stop, indexes=[PIP_MIRROR] if PIP_MIRROR else [""])
    if not ok:
        return fail(f"nnUNet 依赖安装失败：{error}")

    log("正在检查依赖完整性…")
    if not _run_cmd([py, "-m", "pip", "check"], log, should_stop):
        return fail("Python 依赖检查失败")
    ok, mode = check_python(py)
    if not ok:
        return fail("安装后的 nnUNet / PyTorch 验证失败")
    log(f"配置完成：{mode} · {py}")
    return True, py, ""
