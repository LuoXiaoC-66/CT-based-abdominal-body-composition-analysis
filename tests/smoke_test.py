# -*- coding: utf-8 -*-
"""2D 专用版无界面冒烟测试。

运行：
    python tests/smoke_test.py

覆盖固定双模型配置、双分割统计、Excel 导出、三个窗口构建、
子进程错误上报和“停止分割”响应。
"""
import os
import json
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

PASS = 0
FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  [OK] {name}")
    else:
        FAIL += 1
        print(f"  [FAIL] {name} {detail}")


def wait_until(fn, timeout=30.0):
    from PySide6.QtWidgets import QApplication
    deadline = time.time() + timeout
    while time.time() < deadline:
        QApplication.processEvents()
        if fn():
            return True
        time.sleep(0.05)
    QApplication.processEvents()
    return False


def drain_events(count=20):
    from PySide6.QtWidgets import QApplication
    for _ in range(count):
        QApplication.processEvents()
        time.sleep(0.01)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="autoseg_2d_test_"))
    try:
        print("\n== 0. 推理运行时检测 ==")
        from app import seg_env
        check("未随包提供运行时时返回空", seg_env.bundled_python() is None
              or Path(seg_env.bundled_python()).is_file())
        fake_dep_python = tmp / "fake-python.exe"
        fake_dep_python.touch()
        with patch.object(seg_env, "_runtime_missing_packages",
                          side_effect=[["pydicom"], []]), \
                patch.object(seg_env, "_pip_install", return_value=(True, "")) as pip_install:
            deps_ok, deps_error = seg_env.ensure_runtime_dependencies(
                fake_dep_python, lambda _: None)
        check("已有环境缺少 pydicom 时只补装缺失依赖",
              deps_ok and not deps_error and pip_install.call_count == 1
              and "pydicom" in pip_install.call_args.args[1], deps_error)
        download_target = tmp / "https_fallback.zip"
        def fake_powershell_download(url, destination, log, should_stop=None):
            Path(destination).write_bytes(b"downloaded")
            return True, ""
        with patch.object(seg_env.urllib.request, "build_opener",
                          return_value=types.SimpleNamespace(handlers=[])), \
                patch.object(seg_env, "_powershell_download",
                             side_effect=fake_powershell_download) as ps_download:
            fallback_ok, fallback_error = seg_env._download_file(
                "https://example.invalid/python.zip", download_target, lambda _: None)
        check("HTTPS handler 缺失时使用 Windows 下载回退",
              fallback_ok and download_target.read_bytes() == b"downloaded"
              and ps_download.call_count == 1, fallback_error)
        download_target.unlink(missing_ok=True)
        with patch.object(seg_env.urllib.request, "build_opener",
                          return_value=types.SimpleNamespace(handlers=[
                              seg_env.urllib.request.HTTPSHandler()])), \
                patch.object(seg_env.urllib.request, "urlopen",
                             side_effect=seg_env.urllib.error.URLError(
                                 "unknown url type: https")), \
                patch.object(seg_env, "_powershell_download",
                             side_effect=fake_powershell_download) as ps_download:
            fallback_ok, fallback_error = seg_env._download_file(
                "https://example.invalid/python.zip", download_target, lambda _: None)
        check("HTTPS 未知协议错误只触发一次 Windows 下载回退",
              fallback_ok and download_target.read_bytes() == b"downloaded"
              and ps_download.call_count == 1, fallback_error)

        print("\n== 1. 固定模型配置 ==")
        from app.models_config import (
            BODY_MODEL, MUSCLE_MODEL, MODELS, model_problem,
        )
        check("固定模型数量为 2", len(MODELS) == 2)
        body_problem = model_problem(BODY_MODEL)
        check("身体成分模型配置检查可运行",
              not body_problem or "未找到模型文件夹" in body_problem,
              body_problem)
        muscle_problem = model_problem(MUSCLE_MODEL)
        check("肌肉群模型完整性检查有明确提示",
              not muscle_problem
              or "未找到模型文件夹" in muscle_problem
              or "plans.json" in muscle_problem
              or "权重文件" in muscle_problem,
              muscle_problem)
        check("身体成分区域名称正确",
              BODY_MODEL["labels"][4] == "骨骼肌" and BODY_MODEL["labels"][5] == "肌间脂肪")
        check("肌肉群区域名称正确",
              MUSCLE_MODEL["labels"][1] == "腰大肌" and MUSCLE_MODEL["labels"][4] == "竖脊肌")

        print("\n== 2. DICOM 扫描 ==")
        from app.dicom import scan_folder
        dicom_folder = ROOT / "sample_data" / "dicom" / "病人001"
        series = scan_folder(dicom_folder)
        check("示例 DICOM 可扫描", len(series) == 1 and series[0].instance_count == 48,
              f"n={len(series)}")

        print("\n== 3. 双模型统计与 Excel ==")
        from app.measurement import compute_two_models, export_excel_two, match_two
        image = ROOT / "sample_data" / "images" / "case001.nrrd"
        seg = ROOT / "sample_data" / "seg" / "case001.nrrd"
        image_dir = tmp / "images"
        body_dir = tmp / "body"
        muscle_dir = tmp / "muscle"
        for folder in (image_dir, body_dir, muscle_dir):
            folder.mkdir(parents=True)
        shutil.copy2(image, image_dir / "case001.nrrd")
        shutil.copy2(seg, body_dir / "case001.nrrd")
        shutil.copy2(seg, muscle_dir / "case001.nrrd")

        pairs = match_two(image_dir, body_dir, muscle_dir, "")
        check("双模型文件三方匹配", len(pairs) == 1, f"{pairs}")
        metrics = compute_two_models(
            pairs[0][0], pairs[0][1], pairs[0][2],
            BODY_MODEL["labels"], MUSCLE_MODEL["labels"])
        metric_names = {m.name for m in metrics}
        check("双模型统计可运行", len(metrics) == 8, f"n={len(metrics)}")
        check("双模型区域名称分别映射",
              "内脏脂肪" in metric_names and "竖脊肌" in metric_names, f"{metric_names}")

        xlsx = tmp / "result.xlsx"
        export_excel_two(
            pairs, BODY_MODEL["labels"], MUSCLE_MODEL["labels"], xlsx)
        import pandas as pd
        with pd.ExcelFile(xlsx) as book:
            sheets = list(book.sheet_names)
        check("Excel 包含 9 个区域工作表",
              "内脏脂肪" in sheets and "皮下脂肪" in sheets
              and "腰大肌" in sheets and "竖脊肌" in sheets, f"{sheets}")
        check("Excel 包含两个汇总工作表",
              "汇总_体积(cm³)" in sheets and "汇总_平均CT(HU)" in sheets, f"{sheets}")
        check("Excel 总工作表数量正确（9 区域 + 说明 + 2 汇总）",
              len(sheets) == 12, f"{sheets}")

        print("\n== 4. 界面构建 ==")
        from PySide6.QtWidgets import QApplication, QMessageBox
        app = QApplication.instance() or QApplication([])
        from app.style import apply_style
        apply_style(app)
        for name in ("information", "warning", "critical"):
            setattr(QMessageBox, name,
                    staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
        QMessageBox.question = staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes)

        from ui.main_window import MainWindow
        from ui.convert_window import ConvertWindow
        from ui.segment_window import SegmentWindow
        from ui.calculate_window import CalculateWindow
        import ui.segment_window as segmod

        mw = MainWindow()
        mw.show()
        check("主菜单构建成功", mw.isVisible() and "CT身体成分分析系统" in mw.windowTitle())

        cw = ConvertWindow()
        cw.show()
        cw._add_folders([dicom_folder])
        ok_load = wait_until(lambda: cw.arr is not None, timeout=30)
        check("转换窗口加载 DICOM", ok_load)
        check("三视图均已显示", ok_load and all(
            view._image is not None for view in cw.views.values()))

        original_find_python = segmod.find_python_with_nnunet
        original_current_python_check = segmod.current_python_has_nnunet
        segmod.find_python_with_nnunet = lambda: ("C:/software/runtime/python.exe", "GPU")
        segmod.current_python_has_nnunet = lambda: False
        sw = SegmentWindow()
        sw.show()
        check("打开分割界面时显示环境检测提示框",
              sw._env_dialog is not None and sw._env_dialog.isVisible()
              and not sw.btn_start.isEnabled())
        env_checked = wait_until(lambda: sw._env_checked, timeout=10)
        segmod.find_python_with_nnunet = original_find_python
        segmod.current_python_has_nnunet = original_current_python_check
        check("分割窗口构建成功", sw.isVisible())
        check("环境检测在后台完成", env_checked)
        check("运行环境框显示内置 Python 路径和 GPU 状态",
              "C:/software/runtime/python.exe" in sw.label_env.text()
              and "GPU" in sw.label_env.text())
        check("环境检测完成后关闭提示框并允许开始",
              sw._env_dialog is None and sw.btn_start.isEnabled())
        sw._on_segment_log("检测到 GPU 不兼容，正在切换 CPU 并重新加载模型。")
        check("CUDA 回退后环境框更新为 CPU",
              "CPU" in sw.label_env.text() and "GPU 不兼容" in sw.label_env.text())
        sw._set_env_result("C:/software/runtime/python.exe", "CPU")
        check("设备状态解析复用环境检测结果",
              sw._resolve_device_mode(sw.python_path) == "CPU")
        sw.progress.setRange(0, 2)
        sw._set_running = lambda running: None
        original_warning = QMessageBox.warning
        QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
        sw._on_done({"body": 0, "muscle": 0})
        QMessageBox.warning = original_warning
        check("部分病例失败不会显示为正常完成",
              "有病例失败" in sw.label_state.text())
        check("分割窗口使用固定双模型",
              "整体组织" in sw.label_body_model.text()
              and "细分肌群" in sw.label_muscle_model.text())
        check("分割窗口有两个输出路径",
              hasattr(sw, "line_output_body") and hasattr(sw, "line_output_muscle"))
        check("分割窗口已移除模型选择",
              not hasattr(sw, "combo_model") and not hasattr(sw, "_open_model_manager"))
        check("界面提供一键配置且不要求手动选 Python",
              hasattr(sw, "btn_setup")
              and not any(hasattr(sw, name) for name in ("btn_choose", "choose_env")))
        import app.seg_env as envmod
        check("旧显卡选择 CUDA 12.6 wheel",
              envmod.cuda_wheel_plan({"compute_capability": 6.1}) == ["cu126"])
        check("较新显卡优先尝试 CUDA 12.6 与 13.2",
              envmod.cuda_wheel_plan({"compute_capability": 8.9}) == ["cu126", "cu132"])
        check("新架构显卡选择 CUDA 13.2 wheel",
              envmod.cuda_wheel_plan({"compute_capability": 12.0}) == ["cu132"])
        fake_bundled = tmp / "runtime" / "python.exe"
        fake_bundled.parent.mkdir()
        fake_bundled.touch()
        with patch.object(envmod, "RUNTIME_PYTHON", fake_bundled), \
                patch.object(envmod, "_candidate_pythons",
                             lambda discover=True: ["local-gpu"]), \
                patch.object(envmod, "check_python",
                             lambda py, timeout=240: (True, "CPU" if str(py) == str(fake_bundled) else "GPU")):
            preferred_env = envmod.find_python_with_nnunet()
        check("随包 GPU 不兼容时优先复用本机兼容 GPU 环境",
              preferred_env == ("local-gpu", "GPU"), f"{preferred_env}")
        with patch.object(envmod, "RUNTIME_PYTHON", fake_bundled), \
                patch.object(envmod, "_candidate_pythons",
                             lambda discover=True: []), \
                patch.object(envmod, "check_python", lambda py, timeout=240: (True, "CPU")):
            fallback_env = envmod.find_python_with_nnunet()
        check("没有兼容 GPU 环境时保留随包 CPU 运行时",
              fallback_env == (str(fake_bundled), "CPU"), f"{fallback_env}")
        with patch.object(envmod, "_candidate_pythons",
                          side_effect=lambda discover=True: (
                              ["fast-gpu"] if not discover else
                              (_ for _ in ()).throw(AssertionError("不应触发全盘扫描")))), \
                patch.object(envmod, "check_python", lambda py, timeout=240: (True, "GPU")):
            fast_env = envmod.find_python_with_nnunet()
        check("快速发现可用 GPU 环境时跳过全盘扫描",
              fast_env == ("fast-gpu", "GPU"), f"{fast_env}")
        fake_home = tmp / "user_home"
        fake_conda_env = tmp / "custom_conda" / "nnunet"
        fake_conda_env.mkdir(parents=True)
        fake_conda_python = fake_conda_env / "python.exe"
        fake_conda_python.touch()
        conda_registry = fake_home / ".conda" / "environments.txt"
        conda_registry.parent.mkdir(parents=True)
        conda_registry.write_text(str(fake_conda_env), encoding="utf-8")
        with patch.object(envmod.Path, "home", return_value=fake_home), \
                patch.object(envmod.shutil, "which", return_value=None), \
                patch.dict(os.environ, {"CONDA_PREFIX": ""}):
            registered_pythons = envmod._candidate_pythons()
        check("自动发现非默认安装目录登记的训练环境",
              str(fake_conda_python) in registered_pythons)
        scanned_venv = tmp / "discovered_workspace" / ".nnunet_env"
        scanned_site = scanned_venv / "Lib" / "site-packages"
        (scanned_site / "torch").mkdir(parents=True)
        (scanned_site / "nnunetv2").mkdir()
        (scanned_venv / "Scripts").mkdir()
        (scanned_venv / "Scripts" / "python.exe").touch()
        (scanned_venv / "pyvenv.cfg").write_text("home = test", encoding="ascii")
        discovered_venvs = envmod._discover_venv_pythons(
            roots=[tmp / "discovered_workspace"])
        check("按固定磁盘目录扫描发现未登记的 nnUNet venv",
              str(scanned_venv / "Scripts" / "python.exe") in discovered_venvs)
        registered_venv = tmp / "registered_project" / ".nnunet_env"
        registered_venv_python = registered_venv / "Scripts" / "python.exe"
        registered_venv_python.parent.mkdir(parents=True)
        registered_venv_python.touch()
        external_python_file = tmp / "python-environments.txt"
        external_python_file.write_text(str(registered_venv), encoding="utf-8")
        with patch.object(envmod, "EXTERNAL_PYTHONS_FILE", external_python_file), \
                patch.object(envmod, "_DISCOVERY_CACHE", None):
            external_pythons = envmod._candidate_pythons()
        check("按用户登记路径发现软件目录之外的虚拟环境",
              str(registered_venv_python) in external_pythons)
        cached_embed = ROOT / "build" / "windows-gpu" / "python-3.13.9-embed-amd64.zip"
        fake_app_data = tmp / "bootstrap_app_data"
        staged_runtime_dir = fake_app_data / "runtime"
        staged_runtime_python = staged_runtime_dir / "python.exe"
        def fake_download(urls, destination, log_cb, should_stop=None):
            if str(destination).endswith(".zip"):
                shutil.copy2(cached_embed, destination)
            else:
                Path(destination).write_text("# mocked get-pip", encoding="ascii")
            return True, ""
        with patch.object(envmod, "APP_DATA_DIR", fake_app_data), \
                patch.object(envmod, "RUNTIME_DIR", staged_runtime_dir), \
                patch.object(envmod, "RUNTIME_PYTHON", staged_runtime_python), \
                patch.object(envmod, "_download_first", fake_download), \
                patch.object(envmod, "_run_cmd", lambda *a, **k: True):
            bootstrap_ok, bootstrap_error = envmod._ensure_embedded_python(lambda _: None)
        pth_files = list(staged_runtime_dir.glob("python*._pth"))
        check("首次配置可准备免系统 Python 的私有 runtime",
              bootstrap_ok and staged_runtime_python.is_file() and pth_files
              and "Lib\\site-packages" in pth_files[0].read_text(encoding="ascii")
              and "import site" in pth_files[0].read_text(encoding="ascii"),
              bootstrap_error)
        model_errors = []
        QMessageBox.critical = staticmethod(
            lambda parent, title, text, *a, **k: (
                model_errors.append(text), QMessageBox.StandardButton.Ok)[1])
        original_models_ready = segmod.models_ready
        segmod.models_ready = lambda: "模型文件夹缺少 plans.json：测试损坏模型"
        sw.line_input.setText(str(image_dir))
        sw.line_output_body.setText(str(tmp / "ui_body_out"))
        sw.line_output_muscle.setText(str(tmp / "ui_muscle_out"))
        try:
            sw.start_segment()
        finally:
            segmod.models_ready = original_models_ready
        check("模型损坏时阻止开始并给出明确提示",
              sw.worker is None
              and model_errors
              and "模型文件不完整" in model_errors[-1],
              f"worker={sw.worker}, errors={model_errors[-1:]}")

        calc = CalculateWindow()
        calc.show()
        calc.line_image_dir.setText(str(image_dir))
        calc.line_body_dir.setText(str(body_dir))
        calc.line_muscle_dir.setText(str(muscle_dir))
        calc.start_calculate()
        ok_calc = wait_until(
            lambda: calc.calc_worker is not None and not calc.calc_worker.isRunning(),
            timeout=30)
        drain_events()
        check("计算窗口后台任务完成", ok_calc)
        check("计算窗口匹配并显示病例",
              len(calc.pairs) == 1 and calc.table_result.rowCount() == 1,
              f"pairs={len(calc.pairs)}, rows={calc.table_result.rowCount()}")

        from ui.calculate_window import ExportExcelWorker
        ui_xlsx = tmp / "ui_export.xlsx"
        export_errors = []
        export_worker = ExportExcelWorker(
            calc.pairs, calc.body_names, calc.muscle_names, ui_xlsx)
        export_worker.failed.connect(export_errors.append)
        export_worker.start()
        export_done = wait_until(
            lambda: not export_worker.isRunning(), timeout=30)
        drain_events()
        check("界面 Excel 导出线程完成",
              export_done and not export_errors and ui_xlsx.exists(),
              f"errors={export_errors}")

        print("\n== 5. 分割子进程与停止响应 ==")
        import ui.segment_window as segmod
        from ui.segment_window import SegmentWorker

        print("\n== 5a. CUDA 架构错误自动回退 CPU ==")
        from app.segmentation import predict_folder

        class FakeDevice:
            def __init__(self, name):
                self.type = name

            def __str__(self):
                return self.type

        class FakeCuda:
            @staticmethod
            def is_available():
                return True

            @staticmethod
            def empty_cache():
                pass

        class FakePredictor:
            devices = []

            def __init__(self, verbose=False, device=None,
                         perform_everything_on_device=True, install_models=True):
                self.device = device
                self.devices.append(device.type)

            def initialize_from_trained_model_folder(
                    self, model_folder, use_folds, checkpoint_name):
                pass

            def predict_from_files(
                    self, list_of_lists, output_filenames, save_probabilities=False,
                    overwrite=False, num_processes_preprocessing=1,
                    num_processes_segmentation=1):
                if self.device.type == "cuda":
                    raise RuntimeError(
                        "CUDA error: no kernel image is available for execution on the device")
                shutil.copy2(seg, str(output_filenames[0]) + ".nrrd")

        fake_torch = types.ModuleType("torch")
        fake_torch.cuda = FakeCuda()
        fake_torch.device = FakeDevice
        fake_nnunet = types.ModuleType("nnunetv2")
        fake_inference = types.ModuleType("nnunetv2.inference")
        fake_predictor_module = types.ModuleType(
            "nnunetv2.inference.predict_from_raw_data")
        fake_predictor_module.nnUNetPredictor = FakePredictor
        fake_nnunet.inference = fake_inference
        fallback_dir = tmp / "fallback_input"
        fallback_dir.mkdir()
        shutil.copy2(image, fallback_dir / "case001.nrrd")
        fallback_output = tmp / "fallback_output"
        fallback_logs = []
        fallback_state = {"device": None}
        FakePredictor.devices.clear()
        fake_modules = {
            "torch": fake_torch,
            "nnunetv2": fake_nnunet,
            "nnunetv2.inference": fake_inference,
            "nnunetv2.inference.predict_from_raw_data": fake_predictor_module,
        }
        with patch.dict(sys.modules, fake_modules):
            fallback_count = predict_folder(
                fallback_dir, fallback_output,
                {"name": "fallback test", "model_folder": "unused"},
                device="cuda", log_cb=fallback_logs.append,
                device_state=fallback_state)
        check("CUDA 架构错误后 CPU 重试生成分割结果",
              fallback_count == 1 and (fallback_output / "case001.nrrd").is_file()
              and FakePredictor.devices == ["cuda", "cpu"]
              and fallback_state["device"] == "cpu"
              and any("切换 CPU" in line for line in fallback_logs),
              f"count={fallback_count}, devices={FakePredictor.devices}, "
              f"state={fallback_state}")

        unicode_input = str(tmp / "病例输入" / "腹部 NRRD")
        payload = {
            "body_model": BODY_MODEL,
            "muscle_model": MUSCLE_MODEL,
            "input_dir": unicode_input,
            "output_body": str(tmp / "整体组织输出"),
            "output_muscle": str(tmp / "细分肌群输出"),
            "device": "cpu",
        }
        stdin_child = subprocess.run(
            [sys.executable, "-c",
             "import sys; sys.path.insert(0, '.'); "
             "from app.nnunet_infer_script import main_from_stdin; main_from_stdin()"],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=ROOT,
            timeout=30,
        )
        child_events = [json.loads(line) for line in stdin_child.stdout.splitlines() if line.strip()]
        child_error = child_events[-1].get("message", "") if child_events else ""
        check("推理 stdin 配置保留中文路径",
              stdin_child.returncode == 1 and child_events
              and child_events[-1].get("type") == "error"
              and (unicode_input in child_error
                   or unicode_input.replace("\\", "\\\\") in child_error),
              f"exit={stdin_child.returncode}, output={stdin_child.stdout[-500:]}")

        errs = []
        worker = SegmentWorker(
            str(image_dir),
            str(tmp / "out_body_error"),
            str(tmp / "out_muscle_error"),
            BODY_MODEL,
            MUSCLE_MODEL,
            "cpu",
            False,
            False,
            python=sys.executable,
        )
        worker.failed.connect(errs.append)
        worker.start()
        wait_until(lambda: not worker.isRunning(), timeout=180)
        drain_events()
        check("双模型子进程错误可上报", len(errs) > 0, f"{errs[:1]}")

        done_script = tmp / "done_child.py"
        done_script.write_text(
            "import json\n"
            "print(json.dumps({'type':'progress','done':2,'total':2,'message':'完成'}), flush=True)\n"
            "print(json.dumps({'type':'done','count':1,'count_muscle':1}), flush=True)\n",
            encoding="utf-8",
        )
        original_script = segmod._INFER_SCRIPT
        segmod._INFER_SCRIPT = done_script
        try:
            completed = []
            worker_done = SegmentWorker(
                str(image_dir),
                str(tmp / "out_body_done"),
                str(tmp / "out_muscle_done"),
                BODY_MODEL,
                MUSCLE_MODEL,
                "cpu",
                False,
                False,
                python=sys.executable,
            )
            worker_done.done.connect(completed.append)
            worker_done.start()
            wait_until(lambda: not worker_done.isRunning(), timeout=15)
            drain_events()
            check("双模型子进程成功结果可解析",
                  completed == [{"body": 1, "muscle": 1}],
                  f"{completed}")
        finally:
            segmod._INFER_SCRIPT = original_script

        fake_script = tmp / "slow_child.py"
        fake_script.write_text(
            "import json, sys, time\n"
            "def emit(o): print(json.dumps(o, ensure_ascii=False), flush=True)\n"
            "emit({'type':'progress','done':0,'total':20,'message':'开始'})\n"
            "for i in range(1, 21):\n"
            "    time.sleep(0.5)\n"
            "    emit({'type':'progress','done':i,'total':20,'message':str(i)})\n"
            "emit({'type':'done','count':20,'count_muscle':20})\n",
            encoding="utf-8",
        )
        original_script = segmod._INFER_SCRIPT
        segmod._INFER_SCRIPT = fake_script
        try:
            progress = []
            results = []
            worker2 = SegmentWorker(
                str(image_dir),
                str(tmp / "out_body_stop"),
                str(tmp / "out_muscle_stop"),
                BODY_MODEL,
                MUSCLE_MODEL,
                "cpu",
                False,
                False,
                python=sys.executable,
            )
            worker2.progress.connect(lambda i, n, m: progress.append(i))
            worker2.done.connect(results.append)
            worker2.failed.connect(results.append)
            worker2.start()
            started = wait_until(lambda: len(progress) >= 2, timeout=15)
            worker2.stop()
            started_at = time.time()
            stopped = wait_until(lambda: not worker2.isRunning(), timeout=15)
            elapsed = time.time() - started_at
            drain_events()
            check("停止分割能及时结束",
                  started and stopped and elapsed < 12,
                  f"started={started}, stopped={stopped}, elapsed={elapsed:.1f}s")
        finally:
            segmod._INFER_SCRIPT = original_script

        print(f"\n========== 结果：{PASS} 通过，{FAIL} 失败 ==========")
        return 1 if FAIL else 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
