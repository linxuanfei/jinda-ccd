"""PLC 通讯 + IO 卡通讯（仅用标准库实现 Modbus TCP，免第三方依赖）。

现场暂时就两种通讯：
  · PLC 通讯：每次检测完把 OK / NG 写进 PLC 的保持寄存器 / 线圈
  · IO 卡通讯：IO 卡作为触发输入（读一个输入点上升沿 → 让所有相机触发一次）
              同时把结果写到输出线圈（OK 线圈 / NG 线圈）

两者都用 Modbus TCP（绝大多数 PLC、国产 IO 卡都支持）。
"""
from __future__ import annotations

import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any

try:
    from PySide6.QtCore import QObject, Signal
except ImportError:                                  # Qt5 / PySide2
    from PySide2.QtCore import QObject, Signal


class ModbusError(RuntimeError):
    pass


def _mbap(unit: int, pdu: bytes) -> bytes:
    return struct.pack(">HHHB", 1, 0, len(pdu) + 1, unit & 0xFF) + pdu


class ModbusTcpClient:
    """最小的 Modbus TCP 主站：写寄存器/线圈、读保持寄存器/线圈/离散输入。"""

    def __init__(self, host: str, port: int = 502, unit: int = 1, timeout: float = 0.8):
        self.host = str(host or "").strip()
        self.port = int(port or 502)
        self.unit = int(unit or 1)
        self.timeout = float(timeout or 0.8)

    def _request(self, pdu: bytes) -> bytes:
        if not self.host:
            raise ModbusError("没有填 PLC/IO 卡的 IP 地址")
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout) as sk:
                sk.settimeout(self.timeout)
                sk.sendall(_mbap(self.unit, pdu))
                head = self._recv_exact(sk, 7)
                tid, proto, length, unit = struct.unpack(">HHHB", head)
                body = self._recv_exact(sk, max(0, length - 1))
        except ModbusError:
            raise
        except Exception as exc:                          # noqa: BLE001
            raise ModbusError(f"连接 {self.host}:{self.port} 失败：{exc}") from exc
        if not body:
            raise ModbusError("Modbus 响应为空")
        if body[0] & 0x80:
            raise ModbusError(f"Modbus 异常码 {body[1]}")
        return body

    @staticmethod
    def _recv_exact(sk: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            part = sk.recv(n - len(buf))
            if not part:
                break
            buf += part
        return buf

    def write_register(self, addr: int, value: int) -> None:
        self._request(struct.pack(">BHH", 6, int(addr) & 0xFFFF, int(value) & 0xFFFF))

    def write_coil(self, addr: int, on: bool) -> None:
        self._request(struct.pack(">BHH", 5, int(addr) & 0xFFFF, 0xFF00 if on else 0x0000))

    def read_holding(self, addr: int, count: int = 1) -> list[int]:
        body = self._request(struct.pack(">BHH", 3, int(addr) & 0xFFFF, int(count)))
        data = body[2:]
        return [struct.unpack(">H", data[i:i + 2])[0] for i in range(0, min(len(data), count * 2), 2)]

    def _read_bits(self, fc: int, addr: int, count: int = 1) -> list[bool]:
        body = self._request(struct.pack(">BHH", fc, int(addr) & 0xFFFF, int(count)))
        data = body[2:]
        bits = []
        for i in range(count):
            byte = data[i // 8] if i // 8 < len(data) else 0
            bits.append(bool(byte & (1 << (i % 8))))
        return bits

    def read_coils(self, addr: int, count: int = 1) -> list[bool]:
        return self._read_bits(1, addr, count)

    def read_discrete_inputs(self, addr: int, count: int = 1) -> list[bool]:
        return self._read_bits(2, addr, count)


@dataclass
class PlcConfig:
    enabled: bool = False
    host: str = "192.168.1.10"
    port: int = 502
    unit: int = 1
    use_coil: bool = False            # False=保持寄存器，True=线圈
    address: int = 100                # OK/NG 写入的地址
    ok_value: int = 1
    ng_value: int = 2
    heartbeat_address: int = 0        # 0=不用；>0 每次检测时翻转该线圈
    timeout_s: float = 0.8

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "PlcConfig":
        d = dict(d or {})
        c = cls()
        for k in c.__dataclass_fields__:
            if k in d:
                try:
                    cur = getattr(c, k)
                    setattr(c, k, bool(d[k]) if isinstance(cur, bool) else type(cur)(d[k]))
                except Exception:                        # noqa: BLE001
                    pass
        return c

    def client(self) -> ModbusTcpClient:
        return ModbusTcpClient(self.host, self.port, self.unit, self.timeout_s)


@dataclass
class IoCardConfig:
    enabled: bool = False
    host: str = "192.168.1.20"
    port: int = 502
    unit: int = 1
    trigger_addr: int = 0             # 触发输入点地址（离散输入 DI）
    trigger_kind: str = "discrete"    # discrete / coil
    trigger_invert: bool = False      # 默认上升沿（0→1）触发
    use_outputs: bool = True
    ok_coil: int = 0
    ng_coil: int = 1
    pulse_ms: int = 100
    poll_ms: int = 50
    timeout_s: float = 0.5

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | None) -> "IoCardConfig":
        d = dict(d or {})
        c = cls()
        for k in c.__dataclass_fields__:
            if k in d:
                try:
                    cur = getattr(c, k)
                    setattr(c, k, bool(d[k]) if isinstance(cur, bool) else type(cur)(d[k]))
                except Exception:                        # noqa: BLE001
                    pass
        return c

    def client(self) -> ModbusTcpClient:
        return ModbusTcpClient(self.host, self.port, self.unit, self.timeout_s)


class CommsBridge(QObject):
    """运行期通讯桥：PLC 写结果线程 + IO 卡读触发线程。"""

    ioTriggered = Signal()

    def __init__(self, plc: PlcConfig | None = None, io: IoCardConfig | None = None, parent=None):
        super().__init__(parent)
        self.plc = plc or PlcConfig()
        self.io = io or IoCardConfig()
        self._plc_queue: "list[bool]" = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._hb = 0
        self.last_error = ""
        self._last_io = None

    def start(self) -> None:
        self._stop.clear()
        if self.plc.enabled:
            t = threading.Thread(target=self._plc_loop, name="plc-out", daemon=True)
            t.start()
            self._threads.append(t)
        if self.io.enabled:
            t = threading.Thread(target=self._io_loop, name="io-trig", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        self._threads = []

    def send_result(self, ok: bool) -> None:
        # v150：PLC 通讯 和 IO 卡输出 是各自独立的开关 —— 以前没开 PLC 通讯就直接 return，
        #        导致只开了"IO 卡 OK/NG 线圈输出"时结果根本发不出去。现在分别判断。
        if self.plc.enabled:
            with self._lock:
                self._plc_queue.append(bool(ok))
                if len(self._plc_queue) > 50:
                    self._plc_queue = self._plc_queue[-50:]
        if self.io.enabled and self.io.use_outputs:
            try:
                self._pulse_io(bool(ok))
            except Exception as exc:                     # noqa: BLE001
                self.last_error = str(exc)

    def _pulse_io(self, ok: bool) -> None:
        cl = self.io.client()
        addr = self.io.ok_coil if ok else self.io.ng_coil
        cl.write_coil(addr, True)
        time.sleep(max(0, self.io.pulse_ms) / 1000.0)
        cl.write_coil(addr, False)

    def _plc_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                item = self._plc_queue.pop(0) if self._plc_queue else None
            try:
                if item is not None:
                    cl = self.plc.client()
                    if self.plc.use_coil:
                        cl.write_coil(self.plc.address, bool(item))
                    else:
                        cl.write_register(self.plc.address,
                                          self.plc.ok_value if item else self.plc.ng_value)
                    if self.plc.heartbeat_address:
                        self._hb ^= 1
                        cl.write_coil(self.plc.heartbeat_address, bool(self._hb))
                    self.last_error = ""
            except Exception as exc:                     # noqa: BLE001
                self.last_error = str(exc)
            time.sleep(0.05)

    def _io_loop(self) -> None:
        while not self._stop.is_set():
            try:
                cl = self.io.client()
                if self.io.trigger_kind == "coil":
                    v = cl.read_coils(self.io.trigger_addr, 1)[0]
                else:
                    v = cl.read_discrete_inputs(self.io.trigger_addr, 1)[0]
                if self.io.trigger_invert:
                    v = not v
                if self._last_io is False and v is True:
                    self.ioTriggered.emit()
                self._last_io = bool(v)
                self.last_error = ""
            except Exception as exc:                     # noqa: BLE001
                self.last_error = str(exc)
                self._last_io = None
            time.sleep(max(0.01, self.io.poll_ms / 1000.0))
