# -*- coding: utf-8 -*-
"""2D 专用版无界面冒烟测试。

运行：
    python tests/smoke_test.py

覆盖固定双模型配置、双分割统计、Excel 导出、三个窗口构建、
子进程错误上报和“停止分割”响应。
"""
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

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

        sw = SegmentWindow()
        sw.show()
        check("分割窗口构建成功", sw.isVisible())
        check("分割窗口使用固定双模型",
              "整体组织" in sw.label_body_model.text()
              and "细分肌群" in sw.label_muscle_model.text())
        check("分割窗口有两个输出路径",
              hasattr(sw, "line_output_body") and hasattr(sw, "line_output_muscle"))
        check("分割窗口已移除模型选择",
              not hasattr(sw, "combo_model") and not hasattr(sw, "_open_model_manager"))
        model_errors = []
        QMessageBox.critical = staticmethod(
            lambda parent, title, text, *a, **k: (
                model_errors.append(text), QMessageBox.StandardButton.Ok)[1])
        sw.line_input.setText(str(image_dir))
        sw.line_output_body.setText(str(tmp / "ui_body_out"))
        sw.line_output_muscle.setText(str(tmp / "ui_muscle_out"))
        sw.start_segment()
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
