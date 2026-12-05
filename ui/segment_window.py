# -*- coding: utf-8 -*-
"""界面二：固定双 2D 模型自动分割。

本版本不再提供模型选择或模型管理：
  - 身体成分-2D → 身体成分输出文件夹
  - 肌肉群-2D   → 肌肉群输出文件夹

nnUNet 运行环境自动检测与首次自动配置逻辑沿用原版本。
"""
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QVBoxLayout, QWidget,
)

from app.constants import APP_DIR
from app.models_config import BODY_MODEL, MUSCLE_MODEL, models_ready
from app.seg_env import (
    check_python, current_python_has_nnunet, find_python_with_nnunet,
    setup_nnunet_env,
)
from app.segmentation import predict_two_models
from app.style import make_button
from ui.progress_dialog import ProgressDialog

_INFER_SCRIPT = APP_DIR / "app" / "nnunet_infer_script.py"
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_RESULT_EXTENSIONS = (".nrrd", ".nii.gz")


class EnvDetectWorker(QThread):
    """后台检测可用的 nnUNet 环境。"""

    result = Signal(object)     # (python路径, 'GPU'/'CPU') 或 None

    def run(self):
        try:
            res = find_python_with_nnunet()
        except Exception:  # noqa: BLE001
            res = None
        self.result.emit(res)


class PythonCheckWorker(QThread):
    """后台检查用户手动选择的 Python 是否带 nnUNet/torch。"""

    result = Signal(bool, str)  # (是否可用, 'GPU'/'CPU')

    def __init__(self, python_path: str, parent=None):
        super().__init__(parent)
        self.python_path = python_path

    def run(self):
        try:
            ok, mode = check_python(self.python_path)
        except Exception:  # noqa: BLE001
            ok, mode = False, ""
        self.result.emit(ok, mode)


class EnvSetupWorker(QThread):
    """后台自动配置 nnUNet 环境。"""

    log = Signal(str)
    result = Signal(bool, str, str)  # (是否成功, python路径, 错误信息)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            ok, py, err = setup_nnunet_env(
                log_cb=self.log.emit, should_stop=lambda: self._stop)
        except Exception as e:  # noqa: BLE001
            ok, py, err = False, "", str(e)
        self.result.emit(ok, py, err)


class SegmentWorker(QThread):
    """后台依次运行两个 2D 模型。"""

    log = Signal(str)
    progress = Signal(int, int, str)
    done = Signal(object)       # {"body": 数, "muscle": 数}
    failed = Signal(str)

    def __init__(
        self,
        input_dir,
        output_body,
        output_muscle,
        body_model,
        muscle_model,
        device,
        save_probabilities,
        overwrite,
        python=None,
        parent=None,
    ):
        super().__init__(parent)
        self.input_dir = input_dir
        self.output_body = output_body
        self.output_muscle = output_muscle
        self.body_model = body_model
        self.muscle_model = muscle_model
        self.device = device
        self.save_probabilities = save_probabilities
        self.overwrite = overwrite
        self.python = python
        self._stop = False
        self._proc = None
        self._last_done = 0
        self._last_total = 0

    def stop(self):
        self._stop = True
        if self._proc is not None and self._proc.poll() is None:
            try:
                self._proc.terminate()
            except Exception:  # noqa: BLE001
                pass

    @staticmethod
    def _reap(proc):
        try:
            proc.wait(timeout=15)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def run(self):
        if self.python:
            self._run_subprocess()
        else:
            self._run_inprocess()

    def _run_inprocess(self):
        try:
            result = predict_two_models(
                self.input_dir,
                self.output_body,
                self.output_muscle,
                self.body_model,
                self.muscle_model,
                device=self.device,
                save_probabilities=self.save_probabilities,
                overwrite=self.overwrite,
                progress_cb=self._on_progress,
                log_cb=self.log.emit,
                should_stop=lambda: self._stop,
            )
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
            return
        self.done.emit(result)

    def _on_progress(self, done: int, total: int, message: str):
        self._last_done = done
        self._last_total = total
        self.progress.emit(done, total, message)

    def _run_subprocess(self):
        """用检测到的 nnUNet Python 子进程运行两个模型。"""
        body_fd, body_json = tempfile.mkstemp(suffix="_body.json")
        muscle_fd, muscle_json = tempfile.mkstemp(suffix="_muscle.json")
        try:
            with os.fdopen(body_fd, "w", encoding="utf-8") as f:
                json.dump(self.body_model, f, ensure_ascii=False)
            with os.fdopen(muscle_fd, "w", encoding="utf-8") as f:
                json.dump(self.muscle_model, f, ensure_ascii=False)

            cmd = [
                self.python,
                str(_INFER_SCRIPT),
                body_json,
                muscle_json,
                self.input_dir,
                self.output_body,
                self.output_muscle,
            ]
            if self.save_probabilities:
                cmd.append("--save-prob")
            if self.overwrite:
                cmd.append("--overwrite")
            cmd += ["--device", self.device]

            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
            )
            self._proc = proc
            finished = False
            q = queue.Queue()

            # 独立线程负责读管道；主循环保持可响应“停止”
            def _reader():
                try:
                    for line in proc.stdout:
                        q.put(line)
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    q.put(None)

            threading.Thread(target=_reader, daemon=True).start()

            while not finished:
                if self._stop:
                    try:
                        proc.terminate()
                    except Exception:  # noqa: BLE001
                        pass
                    self.log.emit("已停止。")
                    self.done.emit({"body": self._last_done, "muscle": 0})
                    return
                try:
                    line = q.get(timeout=0.2)
                except queue.Empty:
                    continue
                if line is None:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except ValueError:
                    self.log.emit(_ANSI_RE.sub("", line))
                    continue

                kind = obj.get("type")
                if kind == "progress":
                    done = int(obj.get("done", 0) or 0)
                    total = int(obj.get("total", 0) or 0)
                    self._on_progress(done, total, obj.get("message", ""))
                elif kind == "log":
                    self.log.emit(_ANSI_RE.sub("", obj.get("message", "")))
                elif kind == "done":
                    self.done.emit({
                        "body": int(obj.get("count", 0) or 0),
                        "muscle": int(obj.get("count_muscle", 0) or 0),
                    })
                    finished = True
                    break
                elif kind == "error":
                    self.failed.emit(obj.get("message", ""))
                    finished = True
                    break

            if not finished:
                if self._stop:
                    self.log.emit("已停止。")
                    self.done.emit({"body": self._last_done, "muscle": 0})
                elif proc.returncode != 0:
                    self.failed.emit(f"nnUNet 进程异常退出（代码 {proc.returncode}）。")
                else:
                    self.failed.emit("nnUNet 进程未正常完成。")
            self._reap(proc)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"启动 nnUNet 环境失败：{e}")
        finally:
            for path in (body_json, muscle_json):
                try:
                    os.unlink(path)
                except OSError:
                    pass
            self._proc = None


class SegmentWindow(QMainWindow):
    """固定双模型自动分割窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("自动分割")
        self.resize(960, 760)
        self.worker = None
        self.python_path = None
        self._env_worker = None
        self._setup_worker = None
        self._check_worker = None
        self._env_mode = ""
        self._env_mode_python = None
        self._seg_dialog = None

        self._build_ui()
        self._init_env_label()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel("自动分割")
        title.setProperty("class", "pageTitle")
        root.addWidget(title)

        # ---- 固定模型与环境 ----
        box_model = QGroupBox("内置模型与运行环境")
        mb = QVBoxLayout(box_model)

        self.label_body_model = QLabel("")
        self.label_muscle_model = QLabel("")
        self.label_body_model.setWordWrap(True)
        self.label_muscle_model.setWordWrap(True)
        mb.addWidget(self.label_body_model)
        mb.addWidget(self.label_muscle_model)
        self._refresh_model_info()

        env_row = QHBoxLayout()
        env_row.addWidget(QLabel("nnUNet 环境"))
        self.label_env = QLabel("")
        self.label_env.setWordWrap(True)
        env_row.addWidget(self.label_env, 1)
        self.btn_detect = make_button("自动检测")
        self.btn_detect.clicked.connect(self.detect_env)
        self.btn_setup = make_button("自动配置环境", "primary")
        self.btn_setup.clicked.connect(self.setup_env)
        self.btn_choose = make_button("手动选择…")
        self.btn_choose.clicked.connect(self.choose_env)
        env_row.addWidget(self.btn_detect)
        env_row.addWidget(self.btn_setup)
        env_row.addWidget(self.btn_choose)
        mb.addLayout(env_row)
        root.addWidget(box_model)

        # ---- 路径 ----
        box_path = QGroupBox("路径设置")
        pb = QVBoxLayout(box_path)

        self.line_input = QLineEdit()
        self.line_input.setReadOnly(True)
        self.line_input.setPlaceholderText("界面①转换好的 NRRD 文件所在文件夹")
        self.btn_in = self._add_path_row(
            pb, "病例图像", self.line_input, "选择 NRRD 输入文件夹")

        self.line_output_body = QLineEdit()
        self.line_output_body.setReadOnly(True)
        self.line_output_body.setPlaceholderText("整体组织模型输出结果路径")
        self.btn_out_body = self._add_path_row(
            pb, "整体组织", self.line_output_body, "选择整体组织分割输出文件夹")

        self.line_output_muscle = QLineEdit()
        self.line_output_muscle.setReadOnly(True)
        self.line_output_muscle.setPlaceholderText("细分肌群模型输出结果路径")
        self.btn_out_muscle = self._add_path_row(
            pb, "细分肌群", self.line_output_muscle, "选择细分肌群分割输出文件夹")

        hint = QLabel("两个输出文件夹必须不同；每个病例在两个文件夹中各生成一个同名 .nrrd 文件。")
        hint.setProperty("class", "hint")
        hint.setWordWrap(True)
        pb.addWidget(hint)
        root.addWidget(box_path)

        # ---- 选项 ----
        box_opt = QGroupBox("选项")
        ob = QHBoxLayout(box_opt)
        self.check_prob = QCheckBox("保存概率图（会占用大量磁盘空间）")
        self.check_overwrite = QCheckBox("覆盖已有结果")
        ob.addWidget(self.check_prob)
        ob.addWidget(self.check_overwrite)
        ob.addStretch(1)
        root.addWidget(box_opt)

        # ---- 操作 ----
        act = QHBoxLayout()
        self.btn_start = make_button("开始分割", "primary")
        self.btn_start.clicked.connect(self.start_segment)
        self.btn_stop = make_button("停止", "danger")
        self.btn_stop.clicked.connect(self.stop_segment)
        self.btn_stop.setEnabled(False)
        act.addWidget(self.btn_start)
        act.addWidget(self.btn_stop)
        act.addStretch(1)
        root.addLayout(act)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.progress)

        self.label_state = QLabel("")
        self.label_state.setProperty("class", "hint")
        root.addWidget(self.label_state)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setPlaceholderText("运行日志…")
        root.addWidget(self.log_view, 1)

    def _add_path_row(self, layout, label_text, line_edit, caption):
        row = QHBoxLayout()
        row.addWidget(QLabel(label_text))
        row.addWidget(line_edit, 1)
        btn = make_button("选择…")
        btn.clicked.connect(lambda: self._choose_dir(line_edit, caption))
        row.addWidget(btn)
        layout.addLayout(row)
        return btn

    def _refresh_model_info(self):
        def describe(model):
            labels = "、".join(
                f"{label}:{name}" for label, name in sorted(model["labels"].items()))
            return f"• {model['name']}  [标签 {labels}]"

        self.label_body_model.setText(describe(BODY_MODEL))
        self.label_muscle_model.setText(describe(MUSCLE_MODEL))

    # ------------------------------------------------------------- 环境
    def _init_env_label(self):
        self.label_env.setText(
            "便携版已内置 CPU 推理环境，可直接分割；也可手动选择已有的 GPU 环境。")

    def _set_env_result(self, python_path, mode):
        self.python_path = python_path
        self._env_mode = mode
        self._env_mode_python = python_path

    def detect_env(self):
        if self._env_worker is not None and self._env_worker.isRunning():
            return
        dlg = ProgressDialog("正在检测", "正在查找可用的 nnUNet 运行环境…", self)
        self._env_dialog = dlg
        worker = EnvDetectWorker()
        worker.result.connect(lambda res: (dlg.accept(), self._on_env_detected(res)))
        worker.start()
        self._env_worker = worker

    def _on_env_detected(self, res):
        if res:
            py, mode = res
            self._set_env_result(py, mode)
            self.label_env.setText(f"已找到：{py}（{mode}）")
        else:
            self._set_env_result(None, "")
            self.label_env.setText(
                "未找到 nnUNet 环境，可点击“自动配置环境”或“手动选择…”指定已有环境。")

    def choose_env(self):
        py, _ = QFileDialog.getOpenFileName(
            self, "选择安装了 nnUNet 的 python.exe", "", "python.exe")
        if not py:
            return
        self._check_python_async(py, self._on_manual_env_checked)

    def _check_python_async(self, python_path, callback):
        if self._check_worker is not None and self._check_worker.isRunning():
            return
        dlg = ProgressDialog(
            "正在检测环境", "正在检查所选 Python 中的 nnUNet 与 PyTorch…", self)
        self._check_dialog = dlg
        worker = PythonCheckWorker(python_path)
        worker.result.connect(
            lambda ok, mode: (dlg.accept(), callback(python_path, ok, mode)))
        worker.start()
        self._check_worker = worker

    def _on_manual_env_checked(self, python_path, ok, mode):
        if ok:
            self._set_env_result(python_path, mode)
            self.label_env.setText(f"已选择：{python_path}（{mode}）")
        else:
            self._set_env_result(None, "")
            QMessageBox.warning(
                self, "提示",
                "所选 Python 中未检测到 nnUNet V2 / PyTorch，请选择训练环境中的 python.exe。")

    def setup_env(self):
        if self._setup_worker is not None and self._setup_worker.isRunning():
            return
        dlg = ProgressDialog(
            "正在配置环境",
            "正在检测并自动安装 nnUNet 运行环境（首次需要联网，可能耗时较长）…",
            self,
            cancellable=True,
        )
        self._setup_dialog = dlg
        worker = EnvSetupWorker()
        dlg.cancel_requested.connect(worker.request_stop)
        worker.log.connect(
            lambda msg: (dlg.set_message(_ANSI_RE.sub("", msg)),
                         self.log_view.appendPlainText(_ANSI_RE.sub("", msg))))
        worker.result.connect(
            lambda ok, py, err: (dlg.accept(), self._on_setup_done(ok, py, err)))
        worker.start()
        self._setup_worker = worker

    def _on_setup_done(self, ok: bool, py: str, err: str):
        if ok:
            self.python_path = py
            self._env_mode = ""
            self._env_mode_python = None
            self.label_env.setText(f"环境已配置：{py}，正在检测推理设备…")
            self.log_view.appendPlainText("nnUNet 环境配置完成，正在检测推理设备。")
            self._check_python_async(py, self._on_setup_env_checked)
        else:
            self.label_env.setText("nnUNet 环境配置未完成")
            clean_err = _ANSI_RE.sub("", err or "")
            self.log_view.appendPlainText(f"配置未完成：{clean_err}")
            if "已取消" in clean_err:
                QMessageBox.information(self, "已取消", "已取消自动配置，可稍后重试。")
            else:
                QMessageBox.critical(
                    self, "配置失败",
                    f"自动配置 nnUNet 环境失败：\n{clean_err}\n\n"
                    "可点击“手动选择…”指定已有训练环境的 python.exe。")

    def _on_setup_env_checked(self, python_path, ok, mode):
        if ok:
            self._set_env_result(python_path, mode)
            self.label_env.setText(f"环境已就绪：{python_path}（{mode}）")
            msg = f"nnUNet 运行环境已就绪，将使用 {mode} 进行分割。"
            if mode == "CPU":
                msg += "\n\n注意：CPU 推理速度较慢，每个病例可能需要数分钟。"
            QMessageBox.information(self, "配置完成", msg)
        else:
            self._env_mode = ""
            self.label_env.setText("环境已安装，但未通过 PyTorch / nnUNet 检测")
            QMessageBox.warning(
                self, "环境异常",
                "环境已安装，但未通过 PyTorch / nnUNet 检测，请重新自动配置或手动选择环境。")

    def _resolve_device_mode(self, python) -> str:
        """根据已缓存的环境检测结果确定 GPU/CPU。"""
        if python is None:
            try:
                import torch  # noqa: PLC0415
                return "GPU" if torch.cuda.is_available() else "CPU"
            except Exception:  # noqa: BLE001
                return ""
        if self._env_mode_python == python and self._env_mode in ("GPU", "CPU"):
            return self._env_mode
        return ""

    # ------------------------------------------------------------- 路径与分割
    def _choose_dir(self, line_edit: QLineEdit, caption: str):
        folder = QFileDialog.getExistingDirectory(self, caption)
        if folder:
            line_edit.setText(folder)

    def _input_files(self):
        input_dir = Path(self.line_input.text().strip())
        return sorted(
            p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() in _RESULT_EXTENSIONS
        )

    def start_segment(self):
        if self.worker is not None and self.worker.isRunning():
            return

        problem = models_ready()
        if problem:
            QMessageBox.critical(
                self, "模型不可用",
                f"内置 2D 模型文件不完整：\n{problem}\n\n请重新解压完整软件包。")
            self._refresh_model_info()
            return

        input_dir = self.line_input.text().strip()
        output_body = self.line_output_body.text().strip()
        output_muscle = self.line_output_muscle.text().strip()
        if not input_dir or not Path(input_dir).is_dir():
            QMessageBox.warning(self, "提示", "请选择有效的病例 NRRD 输入文件夹。")
            return
        if not output_body or not output_muscle:
            QMessageBox.warning(self, "提示", "请分别选择身体成分和肌肉群两个输出文件夹。")
            return
        try:
            if Path(output_body).resolve() == Path(output_muscle).resolve():
                QMessageBox.warning(self, "提示", "两个输出文件夹不能相同，请分别选择。")
                return
            Path(output_body).mkdir(parents=True, exist_ok=True)
            Path(output_muscle).mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.critical(self, "输出路径不可用", f"无法创建输出文件夹：\n{e}")
            return

        try:
            nrrd_files = self._input_files()
        except OSError as e:
            QMessageBox.critical(self, "读取失败", f"无法读取输入文件夹：\n{e}")
            return
        if not nrrd_files:
            QMessageBox.warning(self, "提示", "输入文件夹中没有 NRRD 文件。")
            return

        if current_python_has_nnunet():
            self._begin_seg(None)
            return
        if self.python_path:
            if self._env_mode_python == self.python_path:
                self._begin_seg(self.python_path)
            else:
                self._check_python_async(self.python_path, self._on_start_env_checked)
            return

        dlg = ProgressDialog("正在检测", "正在查找可用的 nnUNet 运行环境…", self)
        self._env_dialog = dlg
        worker = EnvDetectWorker()
        worker.result.connect(lambda res: (dlg.accept(), self._on_detect_for_start(res)))
        worker.start()
        self._env_worker = worker

    def _on_start_env_checked(self, python_path, ok, mode):
        if ok:
            self._set_env_result(python_path, mode)
            self.label_env.setText(f"已找到：{python_path}（{mode}）")
            self._begin_seg(python_path)
        else:
            self._set_env_result(None, "")
            self._on_detect_for_start(None)

    def _on_detect_for_start(self, res):
        if res:
            py, mode = res
            self._set_env_result(py, mode)
            self.label_env.setText(f"已找到：{py}（{mode}）")
            self._begin_seg(py)
            return

        self._set_env_result(None, "")
        self.label_env.setText("未找到 nnUNet 环境")
        ans = QMessageBox.question(
            self, "未找到 nnUNet 环境",
            "未找到可用的 nnUNet 运行环境。\n\n"
            "是否现在自动安装？\n"
            "软件会自动安装 PyTorch + nnUNet V2，首次需要联网并可能耗时较长。")
        if ans == QMessageBox.StandardButton.Yes:
            self.setup_env()
        else:
            QMessageBox.warning(
                self, "提示",
                "请点击“自动配置环境”自动安装，或“手动选择…”指定已有训练环境的 python.exe。")

    def _begin_seg(self, python):
        input_dir = self.line_input.text().strip()
        output_body = self.line_output_body.text().strip()
        output_muscle = self.line_output_muscle.text().strip()
        total_cases = len(self._input_files())
        total_steps = total_cases * 2

        mode = self._resolve_device_mode(python)
        if mode == "GPU":
            QMessageBox.information(self, "推理设备", "将使用 GPU 进行分割。")
        elif mode == "CPU":
            ans = QMessageBox.question(
                self, "推理设备",
                "当前使用 CPU 进行分割，预测时间可能较长（每个病例可能需要数分钟）。\n"
                "两个 2D 模型会依次运行，是否继续？")
            if ans != QMessageBox.StandardButton.Yes:
                return
        else:
            QMessageBox.warning(
                self, "无法确认推理设备",
                "未能确认当前环境是否支持 GPU，将继续执行；若 GPU 不可用，程序可能自动使用 CPU。")

        self.log_view.clear()
        self.log_view.appendPlainText(f"输入文件夹共 {total_cases} 例，每个病例运行 2 个模型。")
        self.progress.setVisible(True)
        self.progress.setRange(0, total_steps)
        self.progress.setValue(0)
        self._set_running(True)
        self.label_state.setText(f"共 {total_cases} 例，正在加载身体成分 2D 模型…")

        self.worker = SegmentWorker(
            input_dir,
            output_body,
            output_muscle,
            BODY_MODEL,
            MUSCLE_MODEL,
            "auto",
            self.check_prob.isChecked(),
            self.check_overwrite.isChecked(),
            python=python,
        )
        dlg = ProgressDialog(
            "正在分割",
            f"共 {total_cases} 例，两个 2D 模型依次运行，请稍候…",
            self,
            cancellable=True,
        )
        self._seg_dialog = dlg
        dlg.cancel_requested.connect(self.stop_segment)
        self.worker.log.connect(self.log_view.appendPlainText)
        self.worker.progress.connect(self._on_segment_progress)
        self.worker.done.connect(lambda result: (dlg.accept(), self._on_done(result)))
        self.worker.failed.connect(lambda msg: (dlg.accept(), self._on_failed(msg)))
        self.worker.start()

    def _on_segment_progress(self, done: int, total: int, message: str):
        self.progress.setValue(done)
        self.label_state.setText(message)
        if self._seg_dialog is not None:
            self._seg_dialog.set_progress(done, total)
            self._seg_dialog.set_message(message)

    def stop_segment(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
            self.label_state.setText("正在停止…")

    def _set_running(self, running: bool):
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        for widget in (
            self.line_input, self.line_output_body, self.line_output_muscle,
            self.btn_in, self.btn_out_body, self.btn_out_muscle,
            self.check_prob, self.check_overwrite,
            self.btn_detect, self.btn_setup, self.btn_choose,
        ):
            widget.setEnabled(not running)

    def _on_done(self, result):
        if not isinstance(result, dict):
            result = {"body": int(result or 0), "muscle": 0}
        body = int(result.get("body", 0) or 0)
        muscle = int(result.get("muscle", 0) or 0)
        self._set_running(False)
        self.progress.setValue(self.progress.maximum())
        self.label_state.setText(
            f"分割结束：身体成分成功 {body} 例，肌肉群成功 {muscle} 例。")
        self.log_view.appendPlainText(
            f"完成：身体成分 {body} 例，肌肉群 {muscle} 例；详细结果见上方日志。")

    def _on_failed(self, msg: str):
        self._set_running(False)
        self.progress.setVisible(False)
        self.label_state.setText("分割失败。")
        clean_msg = _ANSI_RE.sub("", msg or "")
        self.log_view.appendPlainText(f"错误：{clean_msg}")
        QMessageBox.critical(self, "分割失败", clean_msg)

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.stop()
        super().closeEvent(event)
