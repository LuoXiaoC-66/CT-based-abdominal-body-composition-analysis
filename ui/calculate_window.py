# -*- coding: utf-8 -*-
"""界面三：双 2D 模型分割结果统计。

固定读取：
  - 病例 NRRD 图像
  - 身体成分-2D 分割结果
  - 肌肉群-2D 分割结果

计算 9 个区域的体积与 CT 统计量，并按区域导出 Excel。
"""
from pathlib import Path

import pandas as pd
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QFileDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QMainWindow, QMessageBox, QProgressBar, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from app.measurement import compute_two_models, export_excel_two, match_two
from app.models_config import BODY_MODEL, MUSCLE_MODEL
from app.style import make_button
from ui.progress_dialog import ProgressDialog


class CalculateWorker(QThread):
    """后台计算双模型结果。"""

    progress = Signal(int, int, str)
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, pairs, body_names, muscle_names, parent=None):
        super().__init__(parent)
        self.pairs = pairs
        self.body_names = body_names
        self.muscle_names = muscle_names

    def run(self):
        try:
            rows = []
            total = len(self.pairs)
            region_names = (
                [name for _, name in sorted(self.body_names.items())]
                + [name for _, name in sorted(self.muscle_names.items())]
            )
            for i, (img, seg_body, seg_muscle, name) in enumerate(self.pairs, start=1):
                self.progress.emit(i, total, f"正在计算 {name}（{i}/{total}）")
                metrics = compute_two_models(
                    img, seg_body, seg_muscle, self.body_names, self.muscle_names)
                row = {"病例": name}
                for region_name in region_names:
                    row[f"{region_name}_体积(cm³)"] = ""
                    row[f"{region_name}_平均CT(HU)"] = ""
                for metric in metrics:
                    row[f"{metric.name}_体积(cm³)"] = metric.volume_cm3
                    row[f"{metric.name}_平均CT(HU)"] = metric.mean_hu
                rows.append(row)
            self.result.emit(pd.DataFrame(rows))
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))


class ExportExcelWorker(QThread):
    """后台导出双模型 Excel。"""

    done = Signal(str)
    failed = Signal(str)

    def __init__(self, pairs, body_names, muscle_names, output_path, parent=None):
        super().__init__(parent)
        self.pairs = pairs
        self.body_names = body_names
        self.muscle_names = muscle_names
        self.output_path = output_path

    def run(self):
        try:
            export_excel_two(
                self.pairs, self.body_names, self.muscle_names, self.output_path)
        except Exception as e:  # noqa: BLE001
            self.failed.emit(str(e))
            return
        self.done.emit(self.output_path)


class CalculateWindow(QMainWindow):
    """双模型数据计算窗口。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("数据计算")
        self.resize(1100, 760)
        self.pairs = []
        self.body_names = dict(BODY_MODEL["labels"])
        self.muscle_names = dict(MUSCLE_MODEL["labels"])
        self.calc_worker = None
        self.export_worker = None
        self._calc_dialog = None
        self._export_dialog = None

        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        title = QLabel("数据计算")
        title.setProperty("class", "pageTitle")
        subtitle = QLabel(
            "选择病例图像、整体组织和细分肌群文件夹，自动计算靶区的体积与平均CT值。")
        subtitle.setProperty("class", "pageSubtitle")
        root.addWidget(title)
        root.addWidget(subtitle)

        # ---- 路径 ----
        box_path = QGroupBox("路径设置")
        pb = QVBoxLayout(box_path)

        self.line_image_dir = QLineEdit()
        self.line_image_dir.setReadOnly(True)
        self.line_image_dir.setPlaceholderText("界面①转换好的病例 NRRD 文件夹")
        self.btn_image = self._add_path_row(
            pb, "病例图像", self.line_image_dir, "选择病例图像文件夹")

        self.line_body_dir = QLineEdit()
        self.line_body_dir.setReadOnly(True)
        self.line_body_dir.setPlaceholderText("界面②生成的整体组织模型分割结果文件夹")
        self.btn_body = self._add_path_row(
            pb, "整体组织", self.line_body_dir, "选择整体组织模型分割结果文件夹")

        self.line_muscle_dir = QLineEdit()
        self.line_muscle_dir.setReadOnly(True)
        self.line_muscle_dir.setPlaceholderText("界面②生成的细分肌群模型分割结果文件夹")
        self.btn_muscle = self._add_path_row(
            pb, "细分肌群", self.line_muscle_dir, "选择细分肌群模型分割结果文件夹")

        row_suffix = QHBoxLayout()
        row_suffix.addWidget(QLabel("分割文件后缀"))
        self.line_suffix = QLineEdit()
        self.line_suffix.setPlaceholderText(
            "通常留空；仅当文件名带 _seg 等后缀时填写，例如 _seg")
        row_suffix.addWidget(self.line_suffix, 1)
        pb.addLayout(row_suffix)
        root.addWidget(box_path)

        # ---- 固定标签 ----
        box_label = QGroupBox("固定分割区域")
        lb = QVBoxLayout(box_label)
        body_text = "、".join(
            f"{label}:{name}" for label, name in sorted(self.body_names.items()))
        muscle_text = "、".join(
            f"{label}:{name}" for label, name in sorted(self.muscle_names.items()))
        label_body = QLabel(f"整体组织-2D：{body_text}")
        label_muscle = QLabel(f"细分肌群-2D：{muscle_text}")
        label_body.setWordWrap(True)
        label_muscle.setWordWrap(True)
        lb.addWidget(label_body)
        lb.addWidget(label_muscle)
        hint = QLabel("两个模型使用各自的标签编号，计算时分别映射为上述中文区域名称。")
        hint.setProperty("class", "hint")
        lb.addWidget(hint)
        root.addWidget(box_label)

        # ---- 操作 ----
        act = QHBoxLayout()
        self.btn_calc = make_button("开始计算", "primary")
        self.btn_calc.clicked.connect(self.start_calculate)
        self.btn_export = make_button("导出 Excel", "primary")
        self.btn_export.clicked.connect(self.export_result)
        self.btn_export.setEnabled(False)
        act.addWidget(self.btn_calc)
        act.addWidget(self.btn_export)
        act.addStretch(1)
        root.addLayout(act)

        self.progress = QProgressBar()
        self.progress.setVisible(False)
        root.addWidget(self.progress)
        self.label_state = QLabel("")
        self.label_state.setProperty("class", "hint")
        root.addWidget(self.label_state)

        # ---- 结果预览 ----
        self.table_result = QTableWidget(0, 0)
        self.table_result.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table_result.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive)
        root.addWidget(self.table_result, 1)

    def _add_path_row(self, layout, label_text, line_edit, caption):
        row = QHBoxLayout()
        row.addWidget(QLabel(label_text))
        row.addWidget(line_edit, 1)
        btn = make_button("选择…")
        btn.clicked.connect(lambda: self._choose_dir(line_edit, caption))
        row.addWidget(btn)
        layout.addLayout(row)
        return btn

    def _choose_dir(self, line_edit: QLineEdit, caption: str):
        folder = QFileDialog.getExistingDirectory(self, caption)
        if folder:
            line_edit.setText(folder)

    def _set_inputs_enabled(self, enabled: bool):
        for widget in (
            self.line_image_dir, self.line_body_dir, self.line_muscle_dir,
            self.btn_image, self.btn_body, self.btn_muscle, self.line_suffix,
        ):
            widget.setEnabled(enabled)

    # ------------------------------------------------------------- 计算
    def start_calculate(self):
        if self.calc_worker is not None and self.calc_worker.isRunning():
            return
        image_dir = self.line_image_dir.text().strip()
        body_dir = self.line_body_dir.text().strip()
        muscle_dir = self.line_muscle_dir.text().strip()
        if not image_dir or not Path(image_dir).is_dir():
            QMessageBox.warning(self, "提示", "请选择有效的病例图像文件夹。")
            return
        if not body_dir or not Path(body_dir).is_dir():
            QMessageBox.warning(self, "提示", "请选择有效的身体成分分割文件夹。")
            return
        if not muscle_dir or not Path(muscle_dir).is_dir():
            QMessageBox.warning(self, "提示", "请选择有效的肌肉群分割文件夹。")
            return

        suffix = self.line_suffix.text().strip()
        try:
            pairs = match_two(image_dir, body_dir, muscle_dir, suffix)
            image_count = len(list(Path(image_dir).glob("*.nrrd")))
        except OSError as e:
            QMessageBox.critical(self, "读取失败", f"无法读取文件夹：\n{e}")
            return
        if not pairs:
            QMessageBox.warning(
                self, "提示",
                "未找到三方同时匹配的病例。\n\n请确认两个分割文件夹中的文件名与病例图像一致，"
                "并检查“分割文件后缀”设置。")
            return
        if len(pairs) < image_count:
            ans = QMessageBox.question(
                self, "病例未完全匹配",
                f"图像文件夹共 {image_count} 例，只匹配到 {len(pairs)} 例。\n\n"
                "是否仅计算已匹配的病例？")
            if ans != QMessageBox.StandardButton.Yes:
                return

        self.pairs = pairs
        self.progress.setVisible(True)
        self.progress.setRange(0, len(pairs))
        self.progress.setValue(0)
        self.btn_calc.setEnabled(False)
        self.btn_export.setEnabled(False)
        self._set_inputs_enabled(False)
        self.label_state.setText(f"共匹配到 {len(pairs)} 个病例，开始计算…")

        self.calc_worker = CalculateWorker(
            pairs, self.body_names, self.muscle_names)
        dlg = ProgressDialog(
            "正在计算", "正在计算 9 个区域的体积与平均 CT 值…", self)
        self._calc_dialog = dlg
        self.calc_worker.progress.connect(self._on_calc_progress)
        self.calc_worker.result.connect(
            lambda df: (dlg.accept(), self._on_result(df)))
        self.calc_worker.failed.connect(
            lambda msg: (dlg.accept(), self._on_calc_failed(msg)))
        self.calc_worker.start()

    def _on_calc_progress(self, done: int, total: int, message: str):
        self.progress.setValue(done)
        self.label_state.setText(message)
        if self._calc_dialog is not None:
            self._calc_dialog.set_progress(done, total)
            self._calc_dialog.set_message(message)

    def _on_result(self, df: pd.DataFrame):
        self.progress.setVisible(False)
        self.btn_calc.setEnabled(True)
        self._set_inputs_enabled(True)
        self.label_state.setText(f"计算完成：{len(df)} 个病例。可点击“导出 Excel”。")
        self._fill_table(df)
        self.btn_export.setEnabled(len(df) > 0)

    def _on_calc_failed(self, msg: str):
        self.progress.setVisible(False)
        self.btn_calc.setEnabled(True)
        self.btn_export.setEnabled(False)
        self._set_inputs_enabled(True)
        self.label_state.setText("计算失败。")
        QMessageBox.critical(self, "计算失败", msg)

    def _fill_table(self, df: pd.DataFrame):
        self.table_result.clear()
        self.table_result.setColumnCount(len(df.columns))
        self.table_result.setRowCount(len(df))
        self.table_result.setHorizontalHeaderLabels([str(c) for c in df.columns])
        for r, row in df.iterrows():
            for c, val in enumerate(row):
                if pd.isna(val):
                    text = ""
                elif isinstance(val, float):
                    text = f"{val:g}"
                else:
                    text = str(val)
                self.table_result.setItem(int(r), c, QTableWidgetItem(text))
        self.table_result.resizeColumnsToContents()

    # ------------------------------------------------------------- 导出
    def export_result(self):
        if not self.pairs:
            QMessageBox.information(self, "提示", "请先执行计算。")
            return
        default_name = "CT身体成分_双模型计算结果.xlsx"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 Excel 结果", default_name, "Excel 文件 (*.xlsx)")
        if not path:
            return
        if not path.lower().endswith(".xlsx"):
            path += ".xlsx"

        self.btn_calc.setEnabled(False)
        self.btn_export.setEnabled(False)
        self._set_inputs_enabled(False)
        self.label_state.setText("正在导出 Excel …")
        dlg = ProgressDialog("正在导出", "正在生成双模型分区 Excel…", self)
        self._export_dialog = dlg
        self.export_worker = ExportExcelWorker(
            self.pairs, self.body_names, self.muscle_names, path)
        self.export_worker.done.connect(
            lambda p: (dlg.accept(), self._on_export_done(p)))
        self.export_worker.failed.connect(
            lambda msg: (dlg.accept(), self._on_export_failed(msg)))
        self.export_worker.start()

    def _on_export_done(self, path: str):
        self.btn_calc.setEnabled(True)
        self.btn_export.setEnabled(True)
        self._set_inputs_enabled(True)
        self.label_state.setText(f"已导出：{path}")
        QMessageBox.information(self, "导出成功", f"Excel 已保存到：\n{path}")

    def _on_export_failed(self, msg: str):
        self.btn_calc.setEnabled(True)
        self.btn_export.setEnabled(True)
        self._set_inputs_enabled(True)
        self.label_state.setText("导出失败。")
        QMessageBox.critical(self, "导出失败", msg)
