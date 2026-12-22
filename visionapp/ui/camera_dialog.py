"""相机设置对话框 —— 把迈德威视驱动页常用项搬到软件里。

一页搞定：触发模式（连续 / 硬件触发 / 软件触发）、分辨率（预设 + 自定义）、
曝光（自动 / 手动毫秒 / 微秒）、模拟增益、帧率。
"""
from __future__ import annotations

import json
import os
from typing import Any

from ..qtcompat import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog, QFormLayout,
    QGroupBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout,
)

TRIGGER_ITEMS = [("连续采集", "continuous"), ("硬件触发", "hardware"), ("软件触发", "software")]


def resolution_presets(native_w: int, native_h: int) -> list[tuple[str, int, int]]:
    """按传感器原始分辨率给出常用档位 + 自定义。"""
    nw, nh = int(native_w or 0), int(native_h or 0)
    out: list[tuple[str, int, int]] = []
    if nw > 0 and nh > 0:
        out.append((f"全幅 {nw}×{nh}", nw, nh))
        out.append((f"半幅 {nw // 2}×{nh // 2}", max(16, nw // 2 // 2 * 2), max(16, nh // 2 // 2 * 2)))
        out.append((f"1/3 {nw // 3 // 2 * 2}×{nh // 3 // 2 * 2}",
                    max(16, nw // 3 // 2 * 2), max(16, nh // 3 // 2 * 2)))
    for (w, h) in ((1600, 1339), (1280, 1070), (1024, 856), (800, 668)):
        if nw <= 0 or (w <= nw and h <= nh):
            out.append((f"{w}×{h}", w, h))
    out.append(("自定义…", 0, 0))
    return out


class CameraSettingsDialog(QDialog):
    def __init__(self, current: dict[str, Any], native_w: int, native_h: int, parent=None, source=None):
        super().__init__(parent)
        self._source = source
        self.setWindowTitle("相机设置（迈德威视）")
        self.resize(520, 560)
        cur = dict(current or {})
        root = QVBoxLayout(self)

        # ---------- 触发模式 ----------
        g_trig = QGroupBox("触发模式（三选一）")
        fl = QFormLayout(g_trig)
        self.cb_trigger = QComboBox()
        for label, val in TRIGGER_ITEMS:
            self.cb_trigger.addItem(label, val)
        _i = self.cb_trigger.findData(str(cur.get("trigger") or "continuous"))
        self.cb_trigger.setCurrentIndex(max(0, _i))
        fl.addRow("相机出图方式", self.cb_trigger)
        tip = QLabel("连续采集=一直出图（调机）\n硬件触发=等 PLC 信号才出一帧（产线）\n"
                     "软件触发=通过 IO 卡触发（IO 卡发命令才出一帧）")
        tip.setStyleSheet("color:#8fa3b8;")
        fl.addRow(tip)
        root.addWidget(g_trig)

        # ---------- 分辨率 ----------
        g_res = QGroupBox("分辨率")
        fl2 = QFormLayout(g_res)
        self.cb_res = QComboBox()
        self._presets = resolution_presets(native_w, native_h)
        for label, w, h in self._presets:
            self.cb_res.addItem(label, (w, h))
        fl2.addRow("预设", self.cb_res)

        row = QHBoxLayout()
        self.sp_w = QSpinBox()
        self.sp_w.setRange(16, max(4096, native_w or 4096))
        self.sp_w.setSingleStep(2)
        self.sp_h = QSpinBox()
        self.sp_h.setRange(16, max(4096, native_h or 4096))
        self.sp_h.setSingleStep(2)
        cw = int(cur.get("width") or native_w or 1600)
        ch = int(cur.get("height") or native_h or 1339)
        self.sp_w.setValue(max(16, min(self.sp_w.maximum(), cw)))
        self.sp_h.setValue(max(16, min(self.sp_h.maximum(), ch)))
        row.addWidget(QLabel("宽"))
        row.addWidget(self.sp_w)
        row.addWidget(QLabel("高"))
        row.addWidget(self.sp_h)
        fl2.addRow("自定义宽×高", row)

        self.lbl_native = QLabel(
            f"传感器原始：{native_w}×{native_h}；可在 16 ~ {native_w}×{native_h} 内任意选"
            + ("（x86 版采集后仍会缩到 1600 宽显示，避免内存不足）" if native_w > 1600 else ""))
        self.lbl_native.setWordWrap(True)
        self.lbl_native.setStyleSheet("color:#8fa3b8;")
        fl2.addRow(self.lbl_native)

        self.cb_res.currentIndexChanged.connect(self._on_preset_changed)
        self._on_preset_changed(self.cb_res.currentIndex())
        root.addWidget(g_res)

        # ---------- 曝光 / 增益 ----------
        g_exp = QGroupBox("曝光 / 增益（手动曝光时生效）")
        fl3 = QFormLayout(g_exp)
        self.ck_auto = QCheckBox("自动曝光")
        self.ck_auto.setChecked(bool(cur.get("auto_exposure", False)))
        fl3.addRow(self.ck_auto)
        self.sp_exp_ms = QDoubleSpinBox()
        self.sp_exp_ms.setRange(0.001, 10000.0)
        self.sp_exp_ms.setDecimals(3)
        self.sp_exp_ms.setSuffix(" ms")
        self.sp_exp_ms.setValue(float(cur.get("exposure_ms") or 0.3))
        fl3.addRow("曝光时间", self.sp_exp_ms)
        self.sp_exp_us = QDoubleSpinBox()
        self.sp_exp_us.setRange(1.0, 10000000.0)
        self.sp_exp_us.setDecimals(1)
        self.sp_exp_us.setSuffix(" us")
        self.sp_exp_us.setValue(float(cur.get("exposure_ms") or 0.3) * 1000.0)
        fl3.addRow("曝光时间(微秒)", self.sp_exp_us)
        self.sp_gain = QDoubleSpinBox()
        self.sp_gain.setRange(1.0, 32.0)
        self.sp_gain.setDecimals(2)
        self.sp_gain.setValue(float(cur.get("gain") or 1.0))
        fl3.addRow("模拟增益(倍)", self.sp_gain)
        self.sp_fps = QDoubleSpinBox()
        self.sp_fps.setRange(0.0, 240.0)
        self.sp_fps.setDecimals(1)
        self.sp_fps.setValue(float(cur.get("fps") or 0.0))
        fl3.addRow("帧率 Hz（0=不限制）", self.sp_fps)
        self.sp_bright = QDoubleSpinBox()
        self.sp_bright.setRange(-100.0, 100.0)
        self.sp_bright.setDecimals(0)
        self.sp_bright.setValue(float(cur.get("brightness") or 0.0))
        fl3.addRow("亮度（-100 ~ 100）", self.sp_bright)
        self.sp_contrast = QDoubleSpinBox()
        self.sp_contrast.setRange(0.2, 3.0)
        self.sp_contrast.setSingleStep(0.05)
        self.sp_contrast.setDecimals(2)
        self.sp_contrast.setValue(float(cur.get("contrast") or 1.0))
        fl3.addRow("对比度（0.2 ~ 3.0）", self.sp_contrast)
        root.addWidget(g_exp)

        try:
            btn_vendor = QPushButton("原厂相机设置（全部选项）…")
            btn_vendor.setToolTip("打开迈德威视原厂属性页（分辨率/曝光控制/颜色调整/LUT/图形变换/GigE Vision/视频参数…）")
            btn_vendor.clicked.connect(self._open_vendor_settings)
            root.addWidget(btn_vendor)
        except Exception:                                # noqa: BLE001
            pass
        row_pf = QHBoxLayout()
        btn_save = QPushButton("保存参数到文件…")
        btn_save.setToolTip("把整套相机参数（触发/分辨率/曝光/增益/帧率/亮度/对比度）存成 .json 模板")
        btn_save.clicked.connect(self._save_params_file)
        btn_load = QPushButton("从文件导入参数…")
        btn_load.setToolTip("数据丢失或换机时，直接导入之前保存的相机参数模板")
        btn_load.clicked.connect(self._load_params_file)
        row_pf.addWidget(btn_save)
        row_pf.addWidget(btn_load)
        root.addLayout(row_pf)

        self.sp_exp_ms.valueChanged.connect(lambda v: self._sync_us(v * 1000.0, source="ms"))
        self.sp_exp_us.valueChanged.connect(lambda v: self._sync_us(v / 1000.0, source="us"))

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                              | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)

    def _sync_us(self, value: float, source: str) -> None:
        target = self.sp_exp_us if source == "ms" else self.sp_exp_ms
        target.blockSignals(True)
        target.setValue(max(target.minimum(), min(target.maximum(), value)))
        target.blockSignals(False)

    def _on_preset_changed(self, idx: int) -> None:
        data = self.cb_res.itemData(idx)
        if not data:
            return
        w, h = data
        if w and h:
            self.sp_w.setValue(w)
            self.sp_h.setValue(h)
        self.sp_w.setEnabled(not (w and h) or True)

    def _open_vendor_settings(self) -> None:
        """打开迈德威视原厂相机属性页（SDK 自带窗口，所有选项卡都在里面）。"""
        from ..qtcompat import QDialog, QMessageBox
        src = getattr(self, "_source", None)
        if src is None or not hasattr(src, "show_vendor_setting_page"):
            QMessageBox.information(self, "原厂相机设置", "当前不是迈德威视相机，无法打开原厂属性页。")
            return
        holder = QDialog(self)
        holder.setWindowTitle("迈德威视相机设置（原厂属性页）")
        holder.resize(900, 820)
        try:
            src.show_vendor_setting_page(int(holder.winId()))
        except Exception as exc:                         # noqa: BLE001
            QMessageBox.critical(self, "打不开原厂属性页", str(exc))
            return
        try:
            holder.exec()
        finally:
            try:
                src.hide_vendor_setting_page()
            except Exception:                            # noqa: BLE001
                pass

    def _save_params_file(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, "保存相机参数模板", "相机参数模板.json", "JSON (*.json)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.values(), f, ensure_ascii=False, indent=2)
            self.setWindowTitle("相机设置（迈德威视） —— 已保存参数模板")
        except Exception as exc:                         # noqa: BLE001
            self.setWindowTitle(f"相机设置（保存失败：{exc}）")

    def _load_params_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, "导入相机参数模板", "", "JSON (*.json);;所有文件 (*.*)")
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                d = json.load(f)
        except Exception as exc:                         # noqa: BLE001
            self.setWindowTitle(f"相机设置（导入失败：{exc}）")
            return
        self._apply_values_to_ui(d)

    def _apply_values_to_ui(self, d: dict[str, Any]) -> None:
        i = self.cb_trigger.findData(str(d.get("trigger") or "continuous"))
        if i >= 0:
            self.cb_trigger.setCurrentIndex(i)
        for key, sp in (("width", self.sp_w), ("height", self.sp_h)):
            try:
                if d.get(key):
                    sp.setValue(int(d[key]))
            except Exception:                            # noqa: BLE001
                pass
        try:
            self.ck_auto.setChecked(bool(d.get("auto_exposure", False)))
            self.sp_exp_ms.setValue(float(d.get("exposure_ms") or 0.3))
            self.sp_gain.setValue(float(d.get("gain") or 1.0))
            self.sp_fps.setValue(float(d.get("fps") or 0.0))
            self.sp_bright.setValue(float(d.get("brightness") or 0.0))
            self.sp_contrast.setValue(float(d.get("contrast") or 1.0))
        except Exception:                                # noqa: BLE001
            pass

    def values(self) -> dict[str, Any]:
        return {
            "trigger": self.cb_trigger.currentData(),
            "width": int(self.sp_w.value()),
            "height": int(self.sp_h.value()),
            "auto_exposure": bool(self.ck_auto.isChecked()),
            "exposure_ms": float(self.sp_exp_ms.value()),
            "gain": float(self.sp_gain.value()),
            "fps": float(self.sp_fps.value()),
            "brightness": float(self.sp_bright.value()),
            "contrast": float(self.sp_contrast.value()),
        }
