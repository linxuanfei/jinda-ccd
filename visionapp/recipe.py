"""配方（Recipe）：检测项集合的加载/保存与流水线执行。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from typing import Any

import cv2
import numpy as np

from .core import Frame, Rect
from .calibration import Calibration
from .ops import REGISTRY, Item, ItemResult
from .tracking import TrackConfig, Tracker, shift_rect


@dataclass
class Recipe:
    name: str = "untitled"
    station: int = 1
    camera: str = ""
    items: list[Item] = field(default_factory=list)
    calibration: Calibration = field(default_factory=Calibration)
    track: TrackConfig = field(default_factory=TrackConfig)
    detect_area: Rect | None = None            # 检测区域（黄色大框），检测框必须在其内
    locator: dict[str, Any] = field(default_factory=dict)  # 定位模板：{rect, path, score(1~99)}
    rules: list[dict] = field(default_factory=list)        # 规则设定
    frame_width: int = 0                       # 画框时画面的宽度（分辨率变化时按比例缩放）
    masks: list[list[int]] = field(default_factory=list)   # 屏蔽框 [x,y,w,h]：框内像素不参与检测
    calibrations: dict[str, Any] = field(default_factory=dict)   # 各相机标定 {相机号: 标定字典} —— 相机一/二分开
    track_rules: list[dict] = field(default_factory=list)      # v129 常规跟踪规则 [{from_no,to_no,ref_ids,kind,base}]
    rotations: list[dict] = field(default_factory=list)        # v129 旋转设置 [{range,ref1,ref2,kind}]

    # ---------------------------------------------------------------- 序列化
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Recipe":
        items = []
        for raw in data.get("items", []):
            items.append(
                Item(
                    id=raw["id"],
                    type=raw["type"],
                    roi=Rect.from_any(raw["roi"]) if raw.get("roi") else None,
                    params=raw.get("params", {}),
                    judge=raw.get("judge"),
                    name=raw.get("name", ""),
                    station=int(raw.get("station", data.get("station", 1))),
                )
            )
        # 老配方里的 find_blobs 默认过滤太重（min_area=500 / blur=5 / morph=5），
        # 会把小斑点全过滤掉 → "没抓到斑块"。检测到是旧默认值就自动放宽。
        for _it in items:
            if _it.type == "find_blobs":
                _p = _it.params or {}
                try:
                    _ma = float(_p.get("min_area", 0) or 0)
                    _xa = float(_p.get("max_area", 0) or 0)
                    _bl = float(_p.get("blur", 0) or 0)
                    _mo = float(_p.get("morph_kernel", 0) or 0)
                    # 旧默认（500/50000/5/5）或上一版默认（0/1e9/0/0）→ 统一改成新默认
                    if ((_ma == 500.0 and _xa == 50000.0 and _bl == 5.0 and _mo == 5.0)
                            or (_ma == 0.0 and _xa == 1e9 and _bl == 0.0 and _mo == 0.0)):
                        _p["min_area"] = 25.0
                        _p["max_area"] = 99999.0
                        _p["blur"] = 0
                        _p["morph_kernel"] = 0
                        _p["min_width"] = 2
                        _p["min_height"] = 2
                except Exception:                        # noqa: BLE001
                    pass
        return cls(
            name=data.get("name", "untitled"),
            station=int(data.get("station", 1)),
            camera=data.get("camera", ""),
            items=items,
            track=TrackConfig.from_dict(data.get("track")),
            rules=list(data.get("rules") or []),
            detect_area=(Rect(*data["detect_area"]) if data.get("detect_area") else None),
            locator=dict(data.get("locator") or {}),
            calibration=Calibration.from_dict(data.get("calibration")),
            frame_width=int(data.get("frame_width", 0) or 0),
            masks=[list(x) for x in (data.get("masks") or [])],
            calibrations=dict(data.get("calibrations") or {}),
            track_rules=list(data.get("track_rules") or []),
            rotations=list(data.get("rotations") or []),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "station": self.station,
            "camera": self.camera,
            "calibration": self.calibration.to_dict(),
            "track": self.track.to_dict(),
            "detect_area": list(self.detect_area.as_tuple()) if self.detect_area else None,
            "locator": dict(self.locator or {}),
            "rules": list(self.rules or []),
            "frame_width": int(self.frame_width or 0),
            "masks": [list(x) for x in (self.masks or [])],
            "calibrations": dict(self.calibrations or {}),
            "track_rules": list(self.track_rules or []),
            "rotations": list(self.rotations or []),
            "items": [
                {
                    "id": it.id,
                    "name": it.name,
                    "type": it.type,
                    "station": it.station,
                    "roi": it.roi.as_dict() if it.roi else None,
                    "params": it.params,
                    "judge": it.judge,
                }
                for it in self.items
            ],
        }

    def scale_to(self, width: int) -> bool:
        """画面宽度变了（例如 2592 → 1600）：把所有框/线按比例缩放。返回是否缩放过。"""
        width = int(width or 0)
        if width <= 0 or not self.frame_width or self.frame_width == width:
            return False
        k = float(width) / float(self.frame_width)
        if abs(k - 1.0) < 1e-6:
            return False
        for it in self.items:
            roi = it.roi
            if roi is None:
                continue
            if roi.is_line() and roi.line:
                x1, y1, x2, y2 = roi.line
                it.roi = Rect.from_line(x1 * k, y1 * k, x2 * k, y2 * k)
            else:
                it.roi = Rect(int(round(roi.x * k)), int(round(roi.y * k)),
                              max(1, int(round(roi.w * k))), max(1, int(round(roi.h * k))))
            if it.params.get("cells"):
                it.params["cells"] = [[c[0] * k, c[1] * k, c[2] * k, c[3] * k]
                                      for c in it.params["cells"]]
        self.masks = [[int(round(c[0] * k)), int(round(c[1] * k)),
                       max(1, int(round(c[2] * k))), max(1, int(round(c[3] * k)))]
                      for c in (self.masks or [])]
        if self.detect_area is not None:
            self.detect_area = Rect(int(round(self.detect_area.x * k)),
                                    int(round(self.detect_area.y * k)),
                                    max(1, int(round(self.detect_area.w * k))),
                                    max(1, int(round(self.detect_area.h * k))))
        self.frame_width = width
        return True

    def save(self, path: str) -> None:
        """安全保存：先写 .tmp → 校验 → 再原子替换；保留 .bak 备份（防断电写坏模板）。"""
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        data = json.dumps(self.to_dict(), ensure_ascii=False, indent=2)
        # 先自检：能重新解析、检测项数与当前一致，才允许覆盖原文件
        chk = json.loads(data)
        if len(chk.get("items", [])) != len(self.items):
            raise IOError("模板自检失败：序列化后的检测项数量不一致，已取消保存")
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    old = f.read()
                with open(path + ".bak", "w", encoding="utf-8") as f:
                    f.write(old)
            except Exception:                          # noqa: BLE001
                pass
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:                          # noqa: BLE001
                pass
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: str) -> "Recipe":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


@dataclass
class PipelineResult:
    frame_index: int
    results: dict[str, ItemResult]
    ok: bool
    elapsed_ms: float
    track: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "frame": self.frame_index,
            "ok": self.ok,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "track": self.track,
            "items": {k: v.as_dict() for k, v in self.results.items()},
        }


class Pipeline:
    """按顺序执行配方里的检测项，后项可引用前项结果。"""

    def __init__(self, recipe: Recipe):
        self.recipe = recipe
        self._tracker: Tracker | None = None
        self._track_sig: str = ""

    # ---------------------------------------------------------------- 规则
    def _box_map(self, items: list) -> dict:
        mp = {}
        n = 0
        for it in items:
            if it.roi is None or it.roi.is_line():
                continue
            n += 1
            mp[n] = it
        return mp

    @staticmethod
    def _pick_xy(res):
        if res is None:
            return None
        blobs = getattr(res, "blobs", None) or []
        if not blobs:
            return None
        b = blobs[0]
        pick = getattr(b, "pick", None)
        if pick:
            return float(pick[0]), float(pick[1])
        return float(getattr(b, "cx", 0.0)), float(getattr(b, "cy", 0.0))

    @staticmethod
    def _judge_rule(rule: dict, value: float) -> tuple:
        """按规则里的 设定值/上公差/下公差 判定；没配就返回 (None, '')。"""
        try:
            target = float(rule.get("target", 0) or 0)
            tup = float(rule.get("tol_up", 0) or 0)
            tlo = float(rule.get("tol_lo", 0) or 0)
        except Exception:                                # noqa: BLE001
            return None, ""
        if target == 0 and tup == 0 and tlo == 0:
            return None, ""                              # 没设判定 → 只出数值
        hi = target + (tup if tup else abs(tlo))
        lo = target - (abs(tlo) if tlo else abs(tup))
        if lo > hi:
            lo, hi = hi, lo
        ok = lo <= float(value) <= hi
        return bool(ok), f"设定 {target:g}，允许 {lo:g}~{hi:g}"

    def _apply_rules(self, items: list, ctx: dict) -> bool:
        """按【规则设定】计算 X/Y 距离、参差度、面积并维护基准线；返回规则整体是否 OK。"""
        rules = list(getattr(self.recipe, "rules", []) or [])
        if not rules:
            return True
        import math

        from .ops import Item as _Item

        all_ok = True
        bmap = self._box_map(items)

        def _to_unit(v: float, axis: str):
            """有标定就换算成 mm（X 用 sx，Y 用 sy），没有就还是 px。"""
            _cal = self.recipe.calibration
            _k = _cal.sy if axis == "y" else _cal.sx
            if _cal.valid and _k and _k > 0:
                return float(v) * float(_k), "mm"
            return float(v), "px"
        for idx, rule in enumerate(rules, start=1):
            kind = str(rule.get("kind", "x"))
            fno = int(rule.get("from_no", 0) or 0)
            tno = int(rule.get("to_no", 0) or 0)
            it_a, it_b = bmap.get(fno), bmap.get(tno)
            rid = f"rule{idx}"
            name = str(rule.get("name") or f"规则{idx}")

            if kind == "baseline":
                if it_a is None or it_b is None or abs(tno - fno) != 1:
                    ctx[rid] = ItemResult(rid, "rule", ok=False,
                                          message="基准线为相邻的两个检测框")
                    continue
                pa = self._pick_xy(ctx.get(it_a.id))
                pb = self._pick_xy(ctx.get(it_b.id))
                if pa is None or pb is None:
                    ctx[rid] = ItemResult(rid, "rule", ok=False,
                                          message="基准线需要两个框都抓到斑块")
                    continue
                bid = str(rule.get("base_id") or f"baseline_{fno}_{tno}")
                rule["base_id"] = bid
                line = Rect.from_line(pa[0], pa[1], pb[0], pb[1])
                found = next((it for it in self.recipe.items if it.id == bid), None)
                if found is None:
                    self.recipe.items.append(_Item(id=bid, type="baseline", name=name,
                                                   roi=line, params={}))
                else:
                    found.roi = line
                ctx[rid] = ItemResult(rid, "rule", ok=None, value=None, unit="",
                                      message=f"基准线已生成（框{fno}-框{tno}）")
                continue

            if kind in ("x", "y"):
                base = str(rule.get("base") or "")
                if base.upper().startswith("L"):
                    # 基准是一条直线：范围内每个框分别量到这条线的距离
                    lines = [it for it in self.recipe.items
                             if it.roi is not None and it.roi.is_line()]
                    ln_no = 0
                    try:
                        ln_no = int(base[1:])
                    except Exception:                    # noqa: BLE001
                        ln_no = 0
                    ln = lines[ln_no - 1].roi if 0 < ln_no <= len(lines) else None
                    if ln is None or not ln.line:
                        ctx[rid] = ItemResult(rid, "rule", ok=False,
                                              message=f"基准直线 {base} 不存在")
                        continue
                    x1, y1, x2, y2 = ln.line
                    any_ok = False
                    for no in range(min(fno, tno), max(fno, tno) + 1):
                        it = bmap.get(no)
                        if it is None:
                            continue
                        p = self._pick_xy(ctx.get(it.id))
                        if p is None:
                            r_id = f"{rid}_{no}"
                            ctx[r_id] = ItemResult(r_id, "rule", ok=False,
                                                   message=f"框{no} 内没抓到斑块")
                            all_ok = False
                            continue
                        if kind == "y":
                            raw = p[1] - (y1 + y2) / 2.0
                        else:
                            raw = p[0] - (x1 + x2) / 2.0
                        val, _u = _to_unit(raw, kind)
                        if rule.get("abs", True):
                            val = abs(val)
                        ok, why = self._judge_rule(rule, val)
                        if ok is False:
                            all_ok = False
                        else:
                            any_ok = True
                        r_id = f"{rid}_{no}"
                        ctx[r_id] = ItemResult(
                            r_id, "rule", ok=ok, value=float(val), unit=_u,
                            message=f"框{no}→{base}  " + (why or "")
                                    + (f"  {rule.get('note')}" if rule.get("note") else ""))
                    if not any_ok:
                        all_ok = False
                    continue
                if it_a is None or it_b is None:
                    ctx[rid] = ItemResult(rid, "rule", ok=False, message="起始/结束框未选")
                    continue
                pb = self._pick_xy(ctx.get(it_b.id))
                if pb is None:
                    ctx[rid] = ItemResult(rid, "rule", ok=False, message=f"框{tno} 内没抓到斑块")
                    continue
                if base.isdigit() and int(base) in bmap:
                    # 基准框选了框号：量"结束框的抓取点 → 基准框的抓取点"（如 2 号顶部 到 1 号底部）
                    it_ref = bmap[int(base)]
                    pref = self._pick_xy(ctx.get(it_ref.id))
                    if pref is None:
                        ctx[rid] = ItemResult(rid, "rule", ok=False,
                                              message=f"基准框{base} 内没抓到斑块")
                        continue
                    raw = (pb[0] - pref[0]) if kind == "x" else (pb[1] - pref[1])
                    _ref_txt = f"框{tno}→基准{base}"
                else:
                    pa = self._pick_xy(ctx.get(it_a.id))
                    if pa is None:
                        ctx[rid] = ItemResult(rid, "rule", ok=False,
                                              message=f"框{fno} 内没抓到斑块")
                        continue
                    raw = (pb[0] - pa[0]) if kind == "x" else (pb[1] - pa[1])
                    _ref_txt = f"{fno}→{tno}"
                val, _u = _to_unit(raw, kind)
                if rule.get("abs", True):
                    val = abs(val)
                ok, why = self._judge_rule(rule, val)
                if ok is False:
                    all_ok = False
                ctx[rid] = ItemResult(rid, "rule", ok=ok, value=float(val), unit=_u,
                                      message=_ref_txt + "  " + (why or "")
                                              + (f"  {rule.get('note')}" if rule.get("note") else ""))
                continue

            if kind == "area":
                total = 0.0
                ok = True
                for no in range(min(fno, tno), max(fno, tno) + 1):
                    it = bmap.get(no)
                    res = ctx.get(it.id) if it is not None else None
                    if res is None:
                        ok = False
                        break
                    total += float(getattr(res, "value", 0) or 0)
                if not ok:
                    all_ok = False
                    ctx[rid] = ItemResult(rid, "rule", ok=False, value=total, unit="px2",
                                          message="范围内有框没结果")
                    continue
                jok, why = self._judge_rule(rule, total)
                if jok is False:
                    all_ok = False
                ctx[rid] = ItemResult(rid, "rule", ok=jok, value=float(total), unit="px2",
                                      message=(why or "") + (f"  {rule.get('note')}" if rule.get("note") else ""))
                continue

            if kind == "waviness":
                if it_a is None or it_b is None:
                    ctx[rid] = ItemResult(rid, "rule", ok=False, message="起始/结束框未选")
                    continue
                pa = self._pick_xy(ctx.get(it_a.id))
                pb = self._pick_xy(ctx.get(it_b.id))
                if pa is None or pb is None:
                    ctx[rid] = ItemResult(rid, "rule", ok=False, message="框内没抓到斑块")
                    continue
                ang = math.degrees(math.atan2(pb[1] - pa[1], pb[0] - pa[0]))
                val = abs(ang) if rule.get("abs", True) else ang
                ok, why = self._judge_rule(rule, val)
                if ok is False:
                    all_ok = False
                ctx[rid] = ItemResult(rid, "rule", ok=ok, value=float(val), unit="deg",
                                      message=(why or "") + (f"  {rule.get('note')}" if rule.get("note") else ""))
                continue

        return all_ok

    def run(self, frame: Frame, annotate: bool = True) -> tuple[PipelineResult, np.ndarray | None]:
        import time
        # 调试/界面用：记录本帧实际使用的 items（含跟踪平移后的 ROI）与偏移
        try:
            frame.meta["masks"] = [list(mm) for mm in (self.recipe.masks or [])]
        except Exception:                                # noqa: BLE001
            pass
        self.last_items = list(self.recipe.items)
        self.last_track = None

        # 把标定信息挂到帧上，供算子换算 mm（无标定时置 0，避免复用旧帧残留）
        cal = self.recipe.calibration
        if cal.valid:
            frame.meta["mm_per_px"] = cal.mm_per_px or cal.sx
            frame.meta["x_mm_per_px"] = cal.sx
            frame.meta["y_mm_per_px"] = cal.sy
        else:
            frame.meta["mm_per_px"] = 0.0
            frame.meta["x_mm_per_px"] = 0.0
            frame.meta["y_mm_per_px"] = 0.0

        # ---------------- 跟踪框：先定位产品偏移，再平移所有检测框 ----------------
        track_info: dict[str, Any] | None = None
        items = self.recipe.items
        cfg = self.recipe.track
        if cfg.valid:
            sig = repr(cfg.to_dict())
            if self._tracker is None or sig != self._track_sig:
                self._tracker = Tracker(cfg)
                self._track_sig = sig
            tr = self._tracker.locate(frame)
            track_info = tr.as_dict()
            if not tr.ok:
                # 跟踪失败：不允许按旧坐标硬算，直接判 NG
                bad = {"__track__": ItemResult("__track__", "tracking", ok=False,
                                               message=tr.message)}
                res = PipelineResult(frame.index, bad, False, 0.0, track=track_info)
                img = draw_overlays(frame, res) if annotate else None
                return res, img
            if abs(tr.dx) >= 0.5 or abs(tr.dy) >= 0.5:
                apply_to = set(cfg.apply_to or [])
                items = [
                    replace(it, roi=shift_rect(it.roi, tr.dx, tr.dy))
                    if (not apply_to or it.id in apply_to) else it
                    for it in self.recipe.items
                ]

        # ---------------- 角度纠偏：用两个小框的抓取点定倾斜角，把画面转正 ----------------
        _desk_rule = None
        for _r in (self.recipe.rules or []):
            if _r.get("kind") in ("deskew_h", "deskew_v"):
                _desk_rule = _r
                break
        _desk_deg = None
        if _desk_rule is not None:
            try:
                _bm = self._box_map(items)
                _ia = _bm.get(int(_desk_rule.get("from_no", 0) or 0))
                _ib = _bm.get(int(_desk_rule.get("to_no", 0) or 0))
                if _ia is not None and _ib is not None:
                    _pre = {}
                    for _it in (_ia, _ib):
                        _fn = REGISTRY.get(_it.type)
                        if _fn is not None:
                            _pre[_it.id] = _fn(frame, _it, _pre)
                    _pa = self._pick_xy(_pre.get(_ia.id))
                    _pb = self._pick_xy(_pre.get(_ib.id))
                    if _pa is not None and _pb is not None:
                        import math as _math

                        _theta = _math.degrees(_math.atan2(_pb[1] - _pa[1], _pb[0] - _pa[0]))
                        if _desk_rule.get("kind") == "deskew_h":
                            _rot = _theta
                        else:
                            _rot = _theta + 90.0
                        if abs(_rot) > 359.0:
                            _rot -= 360.0
                        _h, _w = frame.bgr.shape[:2]
                        _M = cv2.getRotationMatrix2D((_w / 2.0, _h / 2.0), _rot, 1.0)
                        _newbgr = cv2.warpAffine(frame.bgr, _M, (_w, _h),
                                                 flags=cv2.INTER_LINEAR,
                                                 borderMode=cv2.BORDER_REPLICATE)

                        def _tf_pt(x, y):
                            return (float(_M[0, 0] * x + _M[0, 1] * y + _M[0, 2]),
                                    float(_M[1, 0] * x + _M[1, 1] * y + _M[1, 2]))

                        def _rot_roi(_roi):
                            if _roi is None:
                                return None
                            if _roi.is_line() and _roi.line:
                                _x1, _y1, _x2, _y2 = _roi.line
                                _a = _tf_pt(_x1, _y1)
                                _b = _tf_pt(_x2, _y2)
                                return Rect.from_line(_a[0], _a[1], _b[0], _b[1])
                            _cs = [_tf_pt(_roi.x, _roi.y), _tf_pt(_roi.x + _roi.w, _roi.y),
                                   _tf_pt(_roi.x + _roi.w, _roi.y + _roi.h), _tf_pt(_roi.x, _roi.y + _roi.h)]
                            _xs = [q[0] for q in _cs]
                            _ys = [q[1] for q in _cs]
                            _nx, _ny = min(_xs), min(_ys)
                            return Rect(int(round(_nx)), int(round(_ny)),
                                        max(1, int(round(max(_xs) - _nx))),
                                        max(1, int(round(max(_ys) - _ny))))

                        _rot_items = []
                        for _it in items:
                            _nroi = _rot_roi(_it.roi)
                            _p = dict(_it.params or {})
                            _cells = _p.get("cells")
                            if _cells:
                                _new_cells = []
                                for _c in _cells:
                                    _cr = _rot_roi(Rect(int(_c[0]), int(_c[1]), int(_c[2]), int(_c[3])))
                                    _new_cells.append([_cr.x, _cr.y, _cr.w, _cr.h])
                                _p["cells"] = _new_cells
                            _rot_items.append(replace(_it, roi=_nroi, params=_p))
                        items = _rot_items
                        _nmeta = dict(frame.meta)
                        frame = Frame(_newbgr, index=frame.index, ts_ns=frame.ts_ns, meta=_nmeta)
                        _desk_deg = float(_rot)
                        self.last_deskew = {"angle": _desk_deg,
                                            "kind": _desk_rule.get("kind"),
                                            "from": _desk_rule.get("from_no"),
                                            "to": _desk_rule.get("to_no")}
            except Exception:                            # noqa: BLE001
                _desk_deg = None

        self.last_items = list(items)      # 本帧实际用的 ROI（含跟踪平移）
        self.last_track = track_info
        # ---------- v129: 定位模板匹配到的偏移 → 所有检测框一起跟着平移 ----------
        try:
            _loc0 = dict(getattr(self.recipe, "locator", {}) or {})
            if _loc0.get("rect") and _loc0.get("path"):
                _lr0 = _loc0["rect"]
                _lr0 = _lr0 if isinstance(_lr0, (list, tuple)) else _lr0.as_tuple()
                _lx0, _ly0, _lw0, _lh0 = [int(v) for v in _lr0]
                _lx3, _ly3, _sc3, _ok3, _mg3 = _match_template(frame, _loc0, _lx0, _ly0, _lw0, _lh0)
                if _ok3:
                    _dx3, _dy3 = _lx3 - _lx0, _ly3 - _ly0
                    if abs(_dx3) >= 0.5 or abs(_dy3) >= 0.5:
                        _new0 = []
                        for _it0 in items:
                            _p0 = dict(_it0.params or {})
                            _cs0 = _p0.get("cells")
                            if _cs0:
                                _p0["cells"] = [[c[0] + _dx3, c[1] + _dy3, c[2], c[3]] for c in _cs0]
                            _new0.append(replace(_it0, roi=shift_rect(_it0.roi, _dx3, _dy3), params=_p0))
                        items = _new0
        except Exception:                                # noqa: BLE001
            pass
        # ---------- v129: 常规跟踪（跟踪对象偏移 → 范围内检测框平移）----------
        try:
            items = _apply_user_tracks(self.recipe, frame, items)
        except Exception:                                # noqa: BLE001
            pass
        # ---------- v129: 旋转设置（两个辅助框定角度 → 画面转正 + 框跟随旋转）----------
        try:
            if getattr(self.recipe, "rotations", None):
                frame, items = _apply_user_rotations(self.recipe, frame, items)
        except Exception:                                # noqa: BLE001
            pass
        self.last_items = list(items)
        t0 = time.perf_counter()
        ctx: dict[str, ItemResult] = {}
        all_ok = True
        for item in items:
            if not item.type:
                continue                     # 空白检测项：还没选检测方式，跳过
            if item.roi is None and item.type == "find_blobs":
                continue                     # 删掉框后留下的空项：不要再拿整幅图去算
            fn = REGISTRY.get(item.type)
            if fn is None:
                ctx[item.id] = ItemResult(item.id, item.type, ok=False, message=f"未知算子 {item.type}")
                all_ok = False
                continue
            try:
                res = fn(frame, item, ctx)
                res.roi = item.roi     # 结果带上框，NG 时画红框用
            except Exception as exc:                       # noqa: BLE001
                res = ItemResult(item.id, item.type, ok=False, message=f"异常: {exc}")
            ctx[item.id] = res
            if res.ok is False:
                all_ok = False

        if _desk_rule is not None:
            try:
                _di = list(self.recipe.rules or []).index(_desk_rule) + 1
                _rid = f"rule{_di}"
                if _desk_deg is not None:
                    _tilt = _desk_deg if _desk_rule.get("kind") == "deskew_h" else _desk_deg - 90.0
                    if _tilt > 90.0:
                        _tilt -= 180.0
                    elif _tilt < -90.0:
                        _tilt += 180.0
                    ctx[_rid] = ItemResult(_rid, "rule", ok=True, value=float(_tilt), unit="deg",
                                           message=f"产品倾斜 {_tilt:+.2f}°，已转正（旋转 {_desk_deg:+.2f}°）")
                else:
                    ctx[_rid] = ItemResult(_rid, "rule", ok=False, value=None, unit="deg",
                                           message="角度纠偏失败：两个取边点没抓到")
                    all_ok = False
            except Exception:                            # noqa: BLE001
                pass

        # ---- 检测区域 + 定位模板校验（现场：模板/检测框都必须在检测区域内）----
        area = getattr(self.recipe, "detect_area", None)
        loc = dict(getattr(self.recipe, "locator", {}) or {})
        guard: list[str] = []
        if area is not None:
            for item in items:
                res = ctx.get(item.id)
                if res is None or item.roi is None:
                    continue
                if not _contains(area, item.roi.as_tuple()):
                    res.ok = False
                    res.message = "检测框超出检测区域"
                    all_ok = False
                    guard.append(f"{item.id} 超出检测区域")
        if loc.get("rect") and loc.get("path"):
            lr = loc["rect"]
            lr = lr if isinstance(lr, (list, tuple)) else lr.as_tuple()
            lx, ly, lw, lh = [int(v) for v in lr]
            ok_loc, msg_loc = True, ""
            if area is not None and not _contains(area, (lx, ly, lw, lh)):
                ok_loc, msg_loc = False, "定位模板超出检测区域 → 定位失败"
            else:
                lx2, ly2, score, ok_loc, msg_loc = _match_template(frame, loc, lx, ly, lw, lh)
                if area is not None and ok_loc and not _contains(area, (lx2, ly2, lw, lh)):
                    ok_loc, msg_loc = False, "匹配位置超出检测区域 → 定位失败"
            if not ok_loc:
                all_ok = False
            ctx["__locator"] = ItemResult(
                item_id="__locator", type="locator", ok=ok_loc,
                value=float(loc.get("score", 0) or 0), unit="",
                message=msg_loc or f"定位 OK（阈值 {loc.get('score')}）")
            guard.append(msg_loc or "定位 OK")

        elapsed = (time.perf_counter() - t0) * 1000.0
        # ---- 规则设定：按框号计算 X/Y/参差度/面积，或生成基准线 ----
        try:
            if not self._apply_rules(items, ctx):
                all_ok = False
        except Exception as _exc:                        # noqa: BLE001
            import traceback as _traceback
            ctx["__rules_error__"] = ItemResult(
                "__rules_error__", "rule", ok=False,
                message=f"规则计算出错：{_exc} | {_traceback.format_exc()[-300:]}")
            all_ok = False
        result = PipelineResult(frame.index, ctx, all_ok, elapsed, track=track_info)
        img = draw_overlays(frame, result) if annotate else None
        return result, img


MASK_ALPHA = 0.45      # 阈值屏蔽区红色蒙版的透明度


def _contains(area, rect) -> bool:
    """rect 是否完全落在 area 内（area/rect 都是 x,y,w,h）。"""
    ax, ay, aw, ah = [int(v) for v in area.as_tuple()]
    x, y, w, h = [int(v) for v in rect]
    return (x >= ax and y >= ay and x + w <= ax + aw and y + h <= ay + ah)


_TPL_CACHE: dict[str, "np.ndarray"] = {}


def _load_template(path: str):
    import os

    from .imgio import imread

    if path in _TPL_CACHE:
        return _TPL_CACHE[path]
    if not os.path.isfile(path):
        return None
    img = imread(path)
    if img is None:
        return None
    _TPL_CACHE[path] = img
    return img


def _match_template(frame: Frame, loc: dict, x: int, y: int, w: int, h: int):
    """用保存的模板图在当前帧搜索；返回 (x, y, score, ok, msg)。"""
    tpl = _load_template(str(loc.get("path", "")))
    if tpl is None:
        return x, y, 0.0, False, "找不到定位模板图片，请重新截取模板"
    gray = frame.bgr if frame.bgr.ndim == 2 else cv2.cvtColor(frame.bgr, cv2.COLOR_BGR2GRAY)
    t = tpl if tpl.ndim == 2 else cv2.cvtColor(tpl, cv2.COLOR_BGR2GRAY)
    if t.shape[0] > gray.shape[0] or t.shape[1] > gray.shape[1]:
        return x, y, 0.0, False, "定位模板比画面还大，请重新截取"
    res = cv2.matchTemplate(gray, t, cv2.TM_CCOEFF_NORMED)
    _min, maxv, _minloc, maxloc = cv2.minMaxLoc(res)
    need = float(loc.get("score", 80) or 80) / 100.0
    nx, ny = int(maxloc[0]), int(maxloc[1])
    if float(maxv) < need:
        return x, y, float(maxv), False, f"定位失败：相似度 {maxv * 100:.0f} < 阈值 {need * 100:.0f}"
    return nx, ny, float(maxv), True, ""


def draw_overlays(frame: Frame, result: PipelineResult) -> np.ndarray:
    """把结果画到画面上（供界面/截图使用）。"""
    img = frame.bgr.copy()
    # 注意：不再把"阈值屏蔽区"整片叠成红色。
    # 现场反馈那会像一块黑色阴影盖在框里；阈值效果请用检测设置里的实时预览看。
    for res in result.results.values():
        for ov in res.overlays:
            kind = ov.get("kind")
            color = ov.get("color", (0, 255, 0))
            if kind == "box":
                x, y, w, h = ov["rect"]
                cv2.rectangle(img, (int(x), int(y)), (int(x + w), int(y + h)), color, 2)
            elif kind == "line":
                p1 = (int(ov["p1"][0]), int(ov["p1"][1]))
                p2 = (int(ov["p2"][0]), int(ov["p2"][1]))
                cv2.line(img, p1, p2, color, 2)
            elif kind == "cross":
                x, y = int(ov["p"][0]), int(ov["p"][1])
                cv2.line(img, (x - 8, y), (x + 8, y), color, 2)
                cv2.line(img, (x, y - 8), (x, y + 8), color, 2)
            elif kind == "text":
                x, y = int(ov["p"][0]), int(ov["p"][1])
                cv2.putText(img, ov.get("text", ""), (x, y), cv2.FONT_HERSHEY_SIMPLEX,
                            0.7, color, 2, cv2.LINE_AA)


    # 每个检测项自己的框：OK 绿、NG 红（现场要"哪个框 NG 一眼看到"）
    for res in result.results.values():
        roi = getattr(res, "roi", None)
        if roi is None:
            continue
        if res.ok is None:
            continue          # 没有判定结果的项（未设规则）不画框、不变红
        col = (0, 200, 0) if res.ok else (0, 0, 255)
        thick = 2 if res.ok else 3
        if getattr(roi, "is_line", lambda: False)() and getattr(roi, "line", None):
            x1, y1, x2, y2 = roi.line
            cv2.line(img, (int(x1), int(y1)), (int(x2), int(y2)), col, thick)
        else:
            cv2.rectangle(img, (int(roi.x), int(roi.y)),
                          (int(roi.x + roi.w), int(roi.y + roi.h)), col, thick)

    status = "OK" if result.ok else "NG"
    color = (0, 200, 0) if result.ok else (0, 0, 255)
    cv2.rectangle(img, (0, 0), (img.shape[1] - 1, 40), (30, 30, 30), -1)
    cv2.putText(img, f"{status}  frame={result.frame_index}  {result.elapsed_ms:.1f}ms",
                (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.9, color, 2, cv2.LINE_AA)

    return img


# ========================= v129: 常规跟踪 / 旋转设置 helpers =========================
def _rect_items_of(items):
    return [it for it in items if it.roi is not None and not it.roi.is_line()]


def _quick_pick(frame, it):
    """用该检测项自己的算子在一帧上快速取抓取点（用于跟踪对象 / 旋转辅助框）。"""
    try:
        fn = REGISTRY.get(getattr(it, "type", ""))
        if fn is None:
            return None
        res = fn(frame, it, {})
        blobs = getattr(res, "blobs", None) or []
        if not blobs:
            return None
        b = blobs[0]
        p = getattr(b, "pick", None) or (getattr(b, "cx", None), getattr(b, "cy", None))
        if p is None or p[0] is None or p[1] is None:
            return None
        return (float(p[0]), float(p[1]))
    except Exception:                                    # noqa: BLE001
        return None


def _apply_user_tracks(recipe, frame, items):
    """常规跟踪：先用跟踪对象框测出偏移(水平看 X / 垂直看 Y)，把 起始框~结束框 内的检测框整体平移。"""
    rules = getattr(recipe, "track_rules", None) or []
    if not rules:
        return items
    rects = _rect_items_of(items)
    for rule in rules:
        try:
            kind = str(rule.get("kind") or "h")
            ref_ids = list(rule.get("ref_ids") or [])
            base = list(rule.get("base") or [])
            if not ref_ids or not base:
                continue
            refs = [it for it in rects if it.id in ref_ids]
            if not refs:
                continue
            deltas = []
            for k, it in enumerate(refs):
                if k >= len(base):
                    break
                p = _quick_pick(frame, it)
                if p is None:
                    continue
                deltas.append((p[0] - float(base[k][0])) if kind == "h" else (p[1] - float(base[k][1])))
            if not deltas:
                continue
            delta = sum(deltas) / float(len(deltas))
            if abs(delta) < 0.01:
                continue
            fi = int(rule.get("from_no") or 1)
            ti = int(rule.get("to_no") or fi)
            if fi > ti:
                fi, ti = ti, fi
            new_items = []
            for n, it in enumerate(items):
                rect_no = None
                if it.roi is not None and not it.roi.is_line():
                    rect_no = sum(1 for x in items[:n + 1] if x.roi is not None and not x.roi.is_line())
                if rect_no is not None and fi <= rect_no <= ti and it.id not in ref_ids:
                    dx = delta if kind == "h" else 0.0
                    dy = delta if kind == "v" else 0.0
                    p2 = dict(it.params or {})
                    cs = p2.get("cells")
                    if cs:
                        p2["cells"] = [[c[0] + dx, c[1] + dy, c[2], c[3]] for c in cs]
                    new_items.append(replace(it, roi=shift_rect(it.roi, dx, dy), params=p2))
                else:
                    new_items.append(it)
            items = new_items
        except Exception:                                # noqa: BLE001
            continue
    return items


def _apply_user_rotations(recipe, frame, items):
    """旋转设置：两个辅助检测框的抓取点连线定角度 → 画面转正（水平/垂直），范围内的框一起旋转。"""
    import math
    rots = getattr(recipe, "rotations", None) or []
    if not rots:
        return frame, items
    try:
        import cv2 as _cv2
    except Exception:                                    # noqa: BLE001
        return frame, items
    for rule in rots:
        try:
            rects = _rect_items_of(items)
            r1 = int(rule.get("ref1") or 0)
            r2 = int(rule.get("ref2") or 0)
            if not (1 <= r1 <= len(rects) and 1 <= r2 <= len(rects)) or r1 == r2:
                continue
            ia, ib = rects[r1 - 1], rects[r2 - 1]
            pa = _quick_pick(frame, ia)
            pb = _quick_pick(frame, ib)
            if pa is None or pb is None:
                continue
            theta = math.degrees(math.atan2(pb[1] - pa[1], pb[0] - pa[0]))
            kind = str(rule.get("kind") or "h")
            rot = theta if kind == "h" else theta - 90.0
            while rot > 180.0:
                rot -= 360.0
            while rot < -180.0:
                rot += 360.0
            if abs(rot) < 0.005:
                continue
            # v130：旋转是"小角度摆正(倾斜纠偏)"，不是 90° 转框。超过最大角度(默认5°) → 不转，避免乱转
            try:
                _maxd = float(rule.get("max_deg", 5.0) or 5.0)
            except Exception:                            # noqa: BLE001
                _maxd = 5.0
            if abs(rot) > _maxd:
                continue
            h, w = frame.bgr.shape[:2]
            M = _cv2.getRotationMatrix2D((w / 2.0, h / 2.0), rot, 1.0)
            newbgr = _cv2.warpAffine(frame.bgr, M, (w, h), flags=_cv2.INTER_LINEAR,
                                     borderMode=_cv2.BORDER_REPLICATE)

            def _tf(x, y):
                return (float(M[0, 0] * x + M[0, 1] * y + M[0, 2]),
                        float(M[1, 0] * x + M[1, 1] * y + M[1, 2]))

            def _rot_roi(roi):
                if roi is None:
                    return None
                if roi.is_line() and roi.line:
                    x1, y1, x2, y2 = roi.line
                    a1 = _tf(x1, y1)
                    b1 = _tf(x2, y2)
                    return Rect.from_line(a1[0], a1[1], b1[0], b1[1])
                cs = [_tf(roi.x, roi.y), _tf(roi.x + roi.w, roi.y),
                      _tf(roi.x + roi.w, roi.y + roi.h), _tf(roi.x, roi.y + roi.h)]
                xs = [q[0] for q in cs]
                ys = [q[1] for q in cs]
                nx, ny = min(xs), min(ys)
                return Rect(int(round(nx)), int(round(ny)),
                            max(1, int(round(max(xs) - nx))), max(1, int(round(max(ys) - ny))))

            new_items = []
            for it in items:
                p2 = dict(it.params or {})
                cs = p2.get("cells")
                if cs:
                    nc = []
                    for c in cs:
                        cr = _rot_roi(Rect(int(c[0]), int(c[1]), int(c[2]), int(c[3])))
                        nc.append([cr.x, cr.y, cr.w, cr.h])
                    p2["cells"] = nc
                new_items.append(replace(it, roi=_rot_roi(it.roi), params=p2))
            items = new_items
            newmeta = dict(frame.meta)
            frame = Frame(newbgr, index=frame.index, ts_ns=frame.ts_ns, meta=newmeta)
        except Exception:                                # noqa: BLE001
            continue
    return frame, items
