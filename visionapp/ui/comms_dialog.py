"""PLC / IO 卡通讯设置对话框（两种都用 Modbus TCP）。"""
from __future__ import annotations

from ..comms import IoCardConfig, ModbusError, PlcConfig
from ..qtcompat import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget,
)


class CommsDialog(QDialog):
    def __init__(self, plc: PlcConfig | None = None, io: IoCardConfig | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PLC / IO 卡通讯设置")
        self.resize(560, 720)
        self.plc = plc or PlcConfig()
        self.io = io or IoCardConfig()
        # v152：内容放进滚动区（小屏时窗口可以缩小，底部 确定/取消 永远点得到）
        _outer = QVBoxLayout(self)
        _outer.setContentsMargins(6, 6, 6, 6)
        _scroll = QScrollArea()
        _scroll.setWidgetResizable(True)
        _scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        _inner = QWidget()
        root = QVBoxLayout(_inner)
        _scroll.setWidget(_inner)
        _outer.addWidget(_scroll, 1)
        _note = QLabel("★ 只是【硬件触发拍照 + 检测/计数】：这里什么都不用设置！\n"
                       "   把顶部 相机模式 选「硬件触发」→ 按【开始】即可（PLC 给相机触发信号就会拍、会检、会计数）。\n"
                       "   下面这些只有需要把 OK/NG 结果写给 PLC 寄存器 / IO 卡输出线圈时才要填。")
        _note.setWordWrap(True)
        _note.setStyleSheet("color:#7fd18a;font-weight:bold;")
        root.addWidget(_note)

        # ---------------- PLC 通讯 ----------------
        g1 = QGroupBox("PLC 通讯（Modbus TCP）—— 每次检测完把 OK/NG 写给 PLC")
        f1 = QFormLayout(g1)
        self.ck_plc = QCheckBox("启用 PLC 通讯")
        self.ck_plc.setChecked(self.plc.enabled)
        f1.addRow(self.ck_plc)
        self.ed_plc_ip = QLineEdit(self.plc.host)
        f1.addRow("PLC IP 地址", self.ed_plc_ip)
        self.sp_plc_port = QSpinBox()
        self.sp_plc_port.setRange(1, 65535)
        self.sp_plc_port.setValue(self.plc.port or 502)
        f1.addRow("端口", self.sp_plc_port)
        self.sp_plc_unit = QSpinBox()
        self.sp_plc_unit.setRange(0, 255)
        self.sp_plc_unit.setValue(self.plc.unit)
        f1.addRow("站号（Unit ID）", self.sp_plc_unit)
        self.cb_plc_type = QComboBox()
        self.cb_plc_type.addItem("保持寄存器（FC06 写/FC03 读）", False)
        self.cb_plc_type.addItem("线圈（FC05 写/FC01 读）", True)
        self.cb_plc_type.setCurrentIndex(1 if self.plc.use_coil else 0)
        f1.addRow("写入地址类型", self.cb_plc_type)
        self.sp_plc_addr = QSpinBox()
        self.sp_plc_addr.setRange(0, 65535)
        self.sp_plc_addr.setValue(self.plc.address)
        f1.addRow("结果地址（OK/NG 写这里）", self.sp_plc_addr)
        self.sp_plc_ok = QSpinBox()
        self.sp_plc_ok.setRange(0, 65535)
        self.sp_plc_ok.setValue(self.plc.ok_value)
        f1.addRow("OK 写入值", self.sp_plc_ok)
        self.sp_plc_ng = QSpinBox()
        self.sp_plc_ng.setRange(0, 65535)
        self.sp_plc_ng.setValue(self.plc.ng_value)
        f1.addRow("NG 写入值", self.sp_plc_ng)
        self.sp_plc_hb = QSpinBox()
        self.sp_plc_hb.setRange(0, 65535)
        self.sp_plc_hb.setValue(self.plc.heartbeat_address)
        self.sp_plc_hb.setToolTip("0 = 不用心跳；>0 = 每次检测翻转这个线圈（给 PLC 做在线确认）")
        f1.addRow("心跳线圈地址（0=不用）", self.sp_plc_hb)
        self.lbl_plc = QLabel("")
        row1 = QHBoxLayout()
        row1.addWidget(self.lbl_plc, 1)
        btn_t1 = QPushButton("测试读取 PLC")
        btn_t1.clicked.connect(self._test_plc)
        row1.addWidget(btn_t1)
        f1.addRow(row1)
        root.addWidget(g1)

        # ---------------- IO 卡通讯 ----------------
        g2 = QGroupBox("IO 卡通讯（Modbus TCP）—— 读触发输入 / 写 OK·NG 输出")
        f2 = QFormLayout(g2)
        self.ck_io = QCheckBox("启用 IO 卡通讯")
        self.ck_io.setChecked(self.io.enabled)
        f2.addRow(self.ck_io)
        self.ed_io_ip = QLineEdit(self.io.host)
        f2.addRow("IO 卡 IP 地址", self.ed_io_ip)
        self.sp_io_port = QSpinBox()
        self.sp_io_port.setRange(1, 65535)
        self.sp_io_port.setValue(self.io.port or 502)
        f2.addRow("端口", self.sp_io_port)
        self.sp_io_unit = QSpinBox()
        self.sp_io_unit.setRange(0, 255)
        self.sp_io_unit.setValue(self.io.unit)
        f2.addRow("站号（Unit ID）", self.sp_io_unit)
        self.cb_io_kind = QComboBox()
        self.cb_io_kind.addItem("离散输入 DI（FC02 读）", "discrete")
        self.cb_io_kind.addItem("线圈（FC01 读）", "coil")
        _ki = self.cb_io_kind.findData(self.io.trigger_kind)
        if _ki >= 0:
            self.cb_io_kind.setCurrentIndex(_ki)
        f2.addRow("触发输入类型", self.cb_io_kind)
        self.sp_io_trig = QSpinBox()
        self.sp_io_trig.setRange(0, 65535)
        self.sp_io_trig.setValue(self.io.trigger_addr)
        f2.addRow("触发输入地址", self.sp_io_trig)
        self.ck_io_inv = QCheckBox("输入取反（低电平有效）")
        self.ck_io_inv.setChecked(self.io.trigger_invert)
        f2.addRow(self.ck_io_inv)
        self.ck_io_out = QCheckBox("检测完输出 OK/NG 线圈")
        self.ck_io_out.setChecked(self.io.use_outputs)
        f2.addRow(self.ck_io_out)
        self.sp_io_ok = QSpinBox()
        self.sp_io_ok.setRange(0, 65535)
        self.sp_io_ok.setValue(self.io.ok_coil)
        f2.addRow("OK 输出线圈地址", self.sp_io_ok)
        self.sp_io_ng = QSpinBox()
        self.sp_io_ng.setRange(0, 65535)
        self.sp_io_ng.setValue(self.io.ng_coil)
        f2.addRow("NG 输出线圈地址", self.sp_io_ng)
        self.sp_io_pulse = QSpinBox()
        self.sp_io_pulse.setRange(10, 5000)
        self.sp_io_pulse.setSuffix(" ms")
        self.sp_io_pulse.setValue(self.io.pulse_ms)
        f2.addRow("输出脉宽", self.sp_io_pulse)
        self.sp_io_poll = QSpinBox()
        self.sp_io_poll.setRange(10, 2000)
        self.sp_io_poll.setSuffix(" ms")
        self.sp_io_poll.setValue(self.io.poll_ms)
        f2.addRow("输入轮询间隔", self.sp_io_poll)
        self.lbl_io = QLabel("")
        row2 = QHBoxLayout()
        row2.addWidget(self.lbl_io, 1)
        btn_t2 = QPushButton("测试读 IO 输入")
        btn_t2.clicked.connect(self._test_io)
        row2.addWidget(btn_t2)
        f2.addRow(row2)
        root.addWidget(g2)

        tip = QLabel("说明：PLC / IO 卡都走 Modbus TCP（默认端口 502）。\n"
                     "IO 卡触发输入出现一次上升沿(0→1) → 软件让所有相机各拍一张并检测；\n"
                     "检测完把 OK/NG 写到 PLC 的寄存器/线圈，以及 IO 卡的 OK/NG 输出线圈。\n"
                     "点 OK 保存后立即生效（运行中的采集会按新配置重启通讯）。")
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#8fa3b8;")
        root.addWidget(tip)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        _outer.addWidget(bb)

    def _test_plc(self) -> None:
        cfg = self.values()[0]
        try:
            cl = cfg.client()
            if cfg.use_coil:
                v = cl.read_coils(cfg.address, 1)
            else:
                v = cl.read_holding(cfg.address, 1)
            self.lbl_plc.setText(f"读取成功：{v}")
        except Exception as exc:                         # noqa: BLE001
            self.lbl_plc.setText(f"失败：{exc}")

    def _test_io(self) -> None:
        cfg = self.values()[1]
        try:
            cl = cfg.client()
            if cfg.trigger_kind == "coil":
                v = cl.read_coils(cfg.trigger_addr, 1)[0]
            else:
                v = cl.read_discrete_inputs(cfg.trigger_addr, 1)[0]
            self.lbl_io.setText(f"读取成功：{'1' if v else '0'}")
        except Exception as exc:                         # noqa: BLE001
            self.lbl_io.setText(f"失败：{exc}")

    def values(self) -> tuple[PlcConfig, IoCardConfig]:
        plc = PlcConfig(
            enabled=self.ck_plc.isChecked(), host=self.ed_plc_ip.text().strip(),
            port=self.sp_plc_port.value(), unit=self.sp_plc_unit.value(),
            use_coil=bool(self.cb_plc_type.currentData()),
            address=self.sp_plc_addr.value(), ok_value=self.sp_plc_ok.value(),
            ng_value=self.sp_plc_ng.value(), heartbeat_address=self.sp_plc_hb.value())
        io = IoCardConfig(
            enabled=self.ck_io.isChecked(), host=self.ed_io_ip.text().strip(),
            port=self.sp_io_port.value(), unit=self.sp_io_unit.value(),
            trigger_kind=str(self.cb_io_kind.currentData()),
            trigger_addr=self.sp_io_trig.value(), trigger_invert=self.ck_io_inv.isChecked(),
            use_outputs=self.ck_io_out.isChecked(), ok_coil=self.sp_io_ok.value(),
            ng_coil=self.sp_io_ng.value(), pulse_ms=self.sp_io_pulse.value(),
            poll_ms=self.sp_io_poll.value())
        return plc, io


