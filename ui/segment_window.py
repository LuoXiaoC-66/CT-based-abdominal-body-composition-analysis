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
    RUNTIME_PYTHON, check_python, current_python_has_nnunet,
    ensure_runtime_dependencies, find_python_with_nnunet, setup_nnunet_env,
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
            if current_python_has_nnunet():
                ok, mode = check_python(sys.executable)
                res = (None, mode) if ok else None
            else:
                res = find_python_with_nnunet()
            if res and res[0]:
                ok, _error = ensure_runtime_dependencies(res[0])
                if not ok:
                    res = None
        except Exception:  # noqa: BLE001
            res = None
        self.result.emit(res)


class EnvSetupWorker(QThread):
    """Download and install a GPU-matched private nnUNet environment."""

    log = Signal(str)
    result = Signal(bool, str, str, str)  # success, python, mode, error

    def __init__(self, parent=None):
        super().__init__(parent)
        self._stop = False

    def request_stop(self):
        self._stop = True

    def run(self):
        try:
            ok, python_path, error = setup_nnunet_env(
                log_cb=self.log.emit, should_stop=lambda: self._stop)
            mode = ""
            if ok:
                ok, mode = check_python(python_path)
                if not ok:
                    error = "环境安装后验证失败，请检查网络或显卡驱动。"
            self.result.emit(ok, python_path, mode, error)
        except Exception as error:  # noqa: BLE001
            self.result.emit(False, "", "", str(error))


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
        frozen_runtime = (
            bool(getattr(sys, "frozen", False))
            and Path(self.python).resolve() == RUNTIME_PYTHON.resolve()
        )
        body_json = muscle_json = None
        try:
            if frozen_runtime:
                cmd = [
                    self.python,
                    "-c",
                    "import os,sys; sys.path.insert(0,os.path.join(os.getcwd(),'app')); "
                    "from nnunet_infer_script import main_from_stdin; main_from_stdin()",
                ]
                stdin_payload = {
                    "body_model": self.body_model,
                    "muscle_model": self.muscle_model,
                    "input_dir": self.input_dir,
                    "output_body": self.output_body,
                    "output_muscle": self.output_muscle,
                    "save_probabilities": self.save_probabilities,
                    "overwrite": self.overwrite,
                    "device": self.device,
                }
            else:
                body_fd, body_json = tempfile.mkstemp(suffix="_body.json")
                muscle_fd, muscle_json = tempfile.mkstemp(suffix="_muscle.json")
                with os.fdopen(body_fd, "w", encoding="utf-8") as f:
                    json.dump(self.body_model, f, ensure_ascii=False)
                with os.fdopen(muscle_fd, "w", encoding="utf-8") as f:
                    json.dump(self.muscle_model, f, ensure_ascii=False)
                cmd = [self.python, str(_INFER_SCRIPT)]
                cmd += [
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
                stdin=subprocess.PIPE if frozen_runtime else None,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
                cwd=str(APP_DIR) if frozen_runtime else None,
            )
            self._proc = proc
            if frozen_runtime:
                try:
                    proc.stdin.write(json.dumps(stdin_payload, ensure_ascii=False))
                    proc.stdin.close()
                except Exception:
                    self._reap(proc)
                    raise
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
                # EOF only means the pipe closed; reap the process before
                # reporting its exit status so it is never shown as None.
                self._reap(proc)
                if self._stop:
                    self.log.emit("已停止。")
                    self.done.emit({"body": self._last_done, "muscle": 0})
                elif proc.returncode != 0:
                    self.failed.emit(
                        f"nnUNet 进程异常退出（代码 {proc.returncode}）。"
                    )
                else:
                    self.failed.emit("nnUNet 进程未正常完成。")
            else:
                self._reap(proc)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(f"启动 nnUNet 环境失败：{e}")
        finally:
            for path in (body_json, muscle_json):
                if path is None:
                    continue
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
        self._env_checked = False
        self._env_mode = ""
        self._env_mode_python = None
        self._env_dialog = None
        self._seg_dialog = None

        self._build_ui()
        self._init_env_label()
        self._detect_environment()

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
        self.btn_setup = make_button("配置环境", "primary")
        self.btn_setup.setToolTip("检测本机 NVIDIA 显卡并安装匹配的 nnUNet 推理环境")
        self.btn_setup.clicked.connect(self.setup_env)
        env_row.addWidget(self.btn_setup)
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
        self.label_env.setText("正在查找已配置的 nnUNet 环境…")

    def _set_env_result(self, python_path, mode):
        self.python_path = python_path
        self._env_mode = mode
        self._env_mode_python = python_path

    def _detect_environment(self):
        self.btn_start.setEnabled(False)
        self.label_env.setText("正在查找已配置的 nnUNet 环境…")
        self._env_dialog = ProgressDialog(
            "正在检测运行环境",
            "正在检查本机已配置的 nnUNet 和 PyTorch 环境，并验证 GPU/CPU 算子。",
            self,
        )
        worker = EnvDetectWorker()
        worker.result.connect(self._on_environment_detected)
        worker.start()
        self._env_worker = worker

    def _on_environment_detected(self, result):
        self._env_checked = True
        if self._env_dialog is not None:
            self._env_dialog.accept()
            self._env_dialog = None
        self.btn_setup.setEnabled(True)
        if result and result[1] in ("GPU", "CPU"):
            python_path, mode = result
            self._set_env_result(python_path, mode)
            runtime_name = "当前 Python 环境" if python_path is None else python_path
            self.label_env.setText(f"{mode} · {runtime_name}")
            self.label_env.setToolTip(runtime_name)
            self.btn_start.setEnabled(True)
        else:
            self._set_env_result(None, "")
            self.label_env.setText("运行环境尚未配置；点击“配置环境”下载并安装适配环境。")
            self.btn_start.setEnabled(False)

    def setup_env(self):
        if self._setup_worker is not None and self._setup_worker.isRunning():
            return
        self.btn_setup.setEnabled(False)
        self.btn_start.setEnabled(False)
        self.label_env.setText("正在为此电脑配置推理环境…")
        self.log_view.clear()
        self._setup_dialog = ProgressDialog(
            "正在配置推理环境",
            "正在检测显卡并准备适配的 PyTorch / nnUNet 环境。GPU 运行时下载较大，可随时停止。",
            self,
            cancellable=True,
        )
        worker = EnvSetupWorker(self)
        self._setup_dialog.cancel_requested.connect(worker.request_stop)
        worker.log.connect(self._on_setup_log)
        worker.result.connect(self._on_setup_finished)
        worker.start()
        self._setup_worker = worker

    def _on_setup_log(self, message):
        clean = _ANSI_RE.sub("", message or "")
        self.log_view.appendPlainText(clean)
        if self._setup_dialog is not None:
            self._setup_dialog.set_message(clean)

    def _on_setup_finished(self, ok, python_path, mode, error):
        if self._setup_dialog is not None:
            self._setup_dialog.accept()
            self._setup_dialog = None
        self.btn_setup.setEnabled(True)
        self._env_checked = True
        if ok and mode in ("GPU", "CPU"):
            self._set_env_result(python_path, mode)
            self.label_env.setText(f"{mode} · {python_path}")
            self.label_env.setToolTip(python_path)
            self.btn_start.setEnabled(True)
            self.log_view.appendPlainText(f"环境配置完成：{mode} · {python_path}")
            return
        self._set_env_result(None, "")
        if "已取消" in (error or ""):
            self.label_env.setText("环境配置已取消；点击“配置环境”可继续。")
            self.btn_start.setEnabled(False)
            return
        self.label_env.setText("环境配置失败，可检查网络后重试。")
        self.btn_start.setEnabled(False)
        clean_error = _ANSI_RE.sub("", error or "环境安装后验证失败。")
        self.log_view.appendPlainText(clean_error)
        QMessageBox.critical(self, "环境配置失败", clean_error)

    def _resolve_device_mode(self, python) -> str:
        """根据已缓存的环境检测结果确定 GPU/CPU。"""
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

        if not self._env_checked:
            QMessageBox.information(self, "运行环境检测中", "正在检查已安装的推理环境，请稍候再开始分割。")
            return
        if self._env_mode in ("GPU", "CPU"):
            self._begin_seg(self.python_path)
            return
        QMessageBox.critical(
            self, "运行环境不可用",
            "未检测到可用的内置 nnUNet 运行环境。请确认软件包中的 runtime 目录完整，"
            "然后重新解压软件包。")

    def _begin_seg(self, python):
        input_dir = self.line_input.text().strip()
        output_body = self.line_output_body.text().strip()
        output_muscle = self.line_output_muscle.text().strip()
        total_cases = len(self._input_files())
        total_steps = total_cases * 2

        mode = self._resolve_device_mode(python)
        if mode not in ("GPU", "CPU"):
            self._set_env_result(None, "")
            self._env_checked = False
            self.label_env.setText("设备状态未确认，正在重新检测…")
            self._detect_environment()
            return
        if mode == "CPU":
            ans = QMessageBox.question(
                self, "推理设备",
                "当前使用 CPU 进行分割，预测时间可能较长（每个病例可能需要数分钟）。\n"
                "两个 2D 模型会依次运行，是否继续？")
            if ans != QMessageBox.StandardButton.Yes:
                return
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
            "cuda" if mode == "GPU" else "cpu",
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
        self.worker.log.connect(self._on_segment_log)
        self.worker.progress.connect(self._on_segment_progress)
        self.worker.done.connect(lambda result: (dlg.accept(), self._on_done(result)))
        self.worker.failed.connect(lambda msg: (dlg.accept(), self._on_failed(msg)))
        self.worker.start()

    def _on_segment_log(self, message: str):
        self.log_view.appendPlainText(message)
        if "正在切换 CPU" in message:
            self._env_mode = "CPU"
            runtime_name = "当前 Python 环境" if self.python_path is None else self.python_path
            self.label_env.setText(f"CPU · {runtime_name}（GPU 不兼容，已回退）")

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
            self.check_prob, self.check_overwrite, self.btn_setup,
        ):
            widget.setEnabled(not running)

    def _on_done(self, result):
        if not isinstance(result, dict):
            result = {"body": int(result or 0), "muscle": 0}
        body = int(result.get("body", 0) or 0)
        muscle = int(result.get("muscle", 0) or 0)
        self._set_running(False)
        self.progress.setValue(self.progress.maximum())
        total_cases = self.progress.maximum() // 2
        summary = f"身体成分成功 {body}/{total_cases} 例，肌肉群成功 {muscle}/{total_cases} 例。"
        if body != total_cases or muscle != total_cases:
            self.label_state.setText(f"分割结束，但有病例失败：{summary}")
            self.log_view.appendPlainText(f"分割未全部成功：{summary} 请检查上方失败病例日志。")
            QMessageBox.warning(self, "部分病例分割失败", f"{summary}\n请查看运行日志中的具体错误。")
        else:
            self.label_state.setText(f"分割完成：{summary}")
            self.log_view.appendPlainText(f"全部病例分割成功：{summary}")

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
