"""启动 VisionApp 图形界面（支持单机位 / 多机位产线）。

用法：
  python tools\\visionapp_gui.py                                  # 按 config/line.json 起 6 机位
  python tools\\visionapp_gui.py --line config\\line.json --run 1
  python tools\\visionapp_gui.py --source folder --path E:\\lin\\mv\\Bin   # 单机位回放
  python tools\\visionapp_gui.py --source uvc --index 0
  python tools\\visionapp_gui.py --source rtsp --url rtsp://10.239.136.1:8554/live

打包成 exe 后同样支持上面的参数，另外多两个实用开关：
  VisionApp.exe --frames 3 --run 1        # 跑 3 帧自动退出（产线/客户现场自检）
  VisionApp.exe --shot D:\\ui.png         # 截一张界面图后退出（无显示器也能验界面）
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from visionapp.qtcompat import QTimer                     # noqa: E402
from visionapp.qtcompat import QApplication          # noqa: E402

from visionapp.paths import app_dir, ensure_data_dir  # noqa: E402
from visionapp.recipe import Recipe                  # noqa: E402
from visionapp.settings import AppSettings           # noqa: E402
from visionapp.stations import LineConfig            # noqa: E402
from visionapp.ui import theme                       # noqa: E402
from visionapp.ui.dialogs import build_source        # noqa: E402
from visionapp.ui.main_window import MainWindow      # noqa: E402

BASE = ensure_data_dir()


def _setup_frozen_output() -> None:
    """exe（无控制台）模式下把 stdout/stderr/异常都写进 logs/gui.log。"""
    if not getattr(sys, "frozen", False):
        return
    log_dir = os.path.join(app_dir(), "logs")
    try:
        os.makedirs(log_dir, exist_ok=True)
        fd = open(os.path.join(log_dir, "gui.log"), "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    except OSError:
        return
    if sys.stdout is None:
        sys.stdout = fd
    if sys.stderr is None:
        sys.stderr = fd

    def _hook(exc_type, exc, tb):
        traceback.print_exception(exc_type, exc, tb, file=fd)
        fd.flush()

    sys.excepthook = _hook
    print(f"\n===== VisionApp 启动 {time.strftime('%Y-%m-%d %H:%M:%S')} =====")


def _attach_shot(app: QApplication, win: MainWindow, path: str) -> None:
    """延时截图并退出（自检/无显示器环境用）。"""

    def grab() -> None:
        try:
            os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
            ok = win.grab().save(path, "PNG")
            print(f"[shot] {path} ok={ok}")
        except Exception:                              # noqa: BLE001
            traceback.print_exc()
        finally:
            win.close()
            app.quit()

    QTimer.singleShot(2000, grab)


def _fit_stations_to_cameras(line, settings):
    """枚举迈德威视相机 → 按驱动里改的相机名(1,2,3,4…)排序 → 1台=机位1, 2台=机位2 …
    识别到 N 台就只留 N 个机位窗口；并把每台相机的 名称/序列号/型号 写进对应机位 source。
    """
    import copy as _copy

    if not settings.get("auto_camera_stations", True):
        return line
    stations = list(getattr(line, "stations", []) or [])
    if not stations:
        return line
    if {st.source.get("kind") for st in stations} != {"mindvision"}:
        return line
    try:
        from visionapp.sources_mindvision import MindVisionSource

        devices = MindVisionSource.list_devices()
    except Exception:                                   # noqa: BLE001
        return line
    if not devices:
        return line
    import re as _re

    def _key(d):
        nm = str(d.get("friendly") or "").strip()
        mm = _re.match(r"\d+", nm)
        return (int(mm.group(0)) if mm else 9999, nm)

    ds = sorted(devices, key=_key)
    n = len(ds)
    if n < len(stations):
        line.stations = stations[:n]
    else:
        base = stations[0]
        for i in range(len(stations), n):
            st = _copy.deepcopy(base)
            st.id = i + 1
            st.name = f"机位{i + 1}"
            line.stations.append(st)
    for i, st in enumerate(line.stations):
        if i < len(ds):
            d = ds[i]
            cfg = dict(getattr(st, "source", {}) or {})
            cfg.update({"kind": "mindvision",
                        "name": str(d.get("friendly") or ""),
                        "serial": str(d.get("serial") or ""),
                        "model": str(d.get("model") or "")})
            cfg.setdefault("trigger", "hardware")
            cfg.setdefault("exposure_ms", 100.0)
            cfg.setdefault("gain", 0)
            st.source = cfg
    try:
        line.save(getattr(line, "_path", "") or "")
    except Exception:                                   # noqa: BLE001
        pass
    print(f"[INFO] 按实际相机数调整为 {n} 个机位（按相机名排序：{[str(d.get('friendly') or '') for d in ds]}）")
    return line


def _after_cameras_opened(win, args, app, errors) -> None:
    """相机连好后的收尾（主线程）：裁机位 / 刷新画面 / 自动开始等。"""
    try:
        for e in errors:
            print(f"[WARN] {e}", file=sys.stderr)
        win.prune_unopened_stations()          # 没开起来的机位不显示
        win._refresh_station_tabs()
        win._refresh_item_list()
        win._sync_view()
        win._refresh_calib_label()
        try:
            _any_src = any(getattr(st, "source", None) is not None for st in win.manager.stations)
            if errors and not _any_src:
                _m = str(errors[0])
                win.statusBar().showMessage("未检测到相机 / 相机连接失败：" + _m, 30000)
                try:
                    win._diag("相机连接失败：" + _m)
                except Exception:
                    pass
            else:
                win.statusBar().showMessage("就绪", 10000)   # v144：连上才显示 就绪；失败显示失败原因
        except Exception:                    # noqa: BLE001
            pass
        if getattr(args, "run", 0):
            win.start_run()
        if getattr(args, "shot", ""):
            _attach_shot(app, win, args.shot)
    except Exception as exc:                       # noqa: BLE001
        try:
            print(f"[WARN] 连接相机失败: {exc}", file=sys.stderr)
            win.statusBar().showMessage(f"相机连接失败：{exc}", 15000)
        except Exception:
            pass


def _open_cameras_after_show(win, args, app) -> None:
    """v133：回退为在主线程连接相机 —— v132 放后台线程后 SDK 崩了
    (fault.log: Fatal Python error: Aborted in sources_mindvision.grab / _loop)。
    迈德威视 SDK 不是线程安全的：Init/打开必须在主线程。"""
    try:
        errors = list(win.manager.open_all())
    except Exception as exc:                       # noqa: BLE001
        errors = [str(exc)]
    _after_cameras_opened(win, args, app, errors)


def main() -> int:
    _setup_frozen_output()
    import time as _tm
    _t0 = _tm.time()
    _tf = None
    try:
        _ldir = os.path.join(BASE, "logs")
        os.makedirs(_ldir, exist_ok=True)
        _tf = open(os.path.join(_ldir, "startup_timing.log"), "a", buffering=1, encoding="utf-8")
        _tf.write("\n=== %s start ===\n" % _tm.strftime("%H:%M:%S"))
    except Exception:
        _tf = None

    def _tp(name):
        try:
            if _tf is not None:
                _tf.write("%7.2fs  %s\n" % (_tm.time() - _t0, name))
        except Exception:
            pass
    try:
        import faulthandler
        _fault = open(os.path.join(BASE, "logs", "fault.log"), "a", buffering=1)
        faulthandler.enable(_fault, all_threads=True)
    except Exception:                                # noqa: BLE001
        pass

    ap = argparse.ArgumentParser()
    ap.add_argument("--line", default="", help="产线配置文件（默认 config/line.json）")
    ap.add_argument("--single", action="store_true", help="强制单机位模式")
    ap.add_argument("--source", default="", choices=["", "synthetic", "folder", "uvc", "rtsp", "mindvision"])
    ap.add_argument("--path", default="")
    ap.add_argument("--index", type=int, default=0)
    ap.add_argument("--url", default="")
    ap.add_argument("--recipe", default="")
    ap.add_argument("--frames", type=int, default=0, help="跑够 N 帧自动退出（0=一直跑）")
    ap.add_argument("--run", type=int, default=0, help="启动后自动开始运行（1=是）")
    ap.add_argument("--shot", default="", help="截一张界面图到该路径后退出（自检用）")
    args = ap.parse_args()

    # --shot 是"截图自检"模式：先跑够 2 秒再截图，所以忽略 --frames 的自动退出，
    # 避免帧数限制先到、还没截图窗口就关了。
    max_frames = 0 if args.shot else args.frames

    settings = AppSettings.load(os.path.join(BASE, "config", "app_settings.json"))
    _tp("settings loaded")
    theme.set_scale(settings.ui_scale)          # 界面缩放（现场嫌字小，默认 1.25）
    app = QApplication(sys.argv)
    theme.apply(app)

    _tp("QApplication+theme ready")
    use_line = not args.single and not args.source and not args.recipe
    if use_line:
        line_path = args.line or os.path.join(BASE, "config", "line.json")
        if not os.path.isabs(line_path):
            line_path = os.path.join(BASE, line_path)
        if not os.path.exists(line_path):
            print(f"[ERR] 找不到产线配置: {line_path}", file=sys.stderr)
            return 2
        line = LineConfig.load(line_path)
        _tp("line loaded")
        line = _fit_stations_to_cameras(line, settings)
        try:                                        # v131: 把裁剪/命名的机位配置真正持久化
            line.save(line_path)
        except Exception:                           # noqa: BLE001
            pass
        _tp("_fit_stations_to_cameras done")
        win = MainWindow(line=line, max_frames=max_frames, settings=settings)
        _tp("MainWindow constructed")
        # v131: 先把界面显示出来（1~2 秒），相机连接放到事件循环里做 → 打开不再干等十几秒
        win.show()
        try:
            win.statusBar().showMessage("相机连接中…")      # v137：左下角先提示连接中
        except Exception:                    # noqa: BLE001
            pass
        try:
            app.processEvents()             # 先把界面画出来（显示窗口），再去干别的
        except Exception:                    # noqa: BLE001
            pass
        _tp("shown (UI first)")
        QTimer.singleShot(800, lambda: _open_cameras_after_show(win, args, app))   # v139: 回到800ms(实测50ms时界面来不及画→要等连相机完才见窗口)
        return app.exec()

    # ---------------- 单机位模式 ----------------
    recipe_path = args.recipe
    if not recipe_path:
        recipe_path = settings.get("last_recipe", "") or os.path.join(BASE, "recipes", "sim_demo.json")
    if recipe_path and not os.path.isabs(recipe_path):
        recipe_path = os.path.join(BASE, recipe_path)
    if recipe_path and os.path.exists(recipe_path):
        recipe = Recipe.load(recipe_path)
        path = recipe_path
    else:
        recipe = Recipe(name="untitled")
        path = ""

    src_cfg = dict(settings.get("last_source", {}))
    if args.source:
        src_cfg = {"kind": args.source,
                   "path": args.path or src_cfg.get("path", ""),
                   "index": args.index,
                   "url": args.url or src_cfg.get("url", "")}
    if src_cfg.get("kind") == "folder" and not src_cfg.get("path"):
        print("[ERR] folder 源需要 --path <图片目录>", file=sys.stderr)
        return 2
    src = build_source(src_cfg)
    try:
        src.open()
    except Exception as exc:                            # noqa: BLE001
        print(f"[ERR] 帧源打开失败: {exc}", file=sys.stderr)
        return 2

    win = MainWindow(recipe, src, path=path, max_frames=max_frames, settings=settings)
    win.show()
    if args.run:
        win.start_run()
    if args.shot:
        _attach_shot(app, win, args.shot)
    return app.exec()


def _startup_guard() -> int:
    """启动异常一律写日志（logs\startup-error.log），并尽量弹窗告诉用户。"""
    import traceback

    try:
        return main()
    except SystemExit:
        raise
    except BaseException as exc:                       # noqa: BLE001
        try:
            base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            d = os.path.join(base, "logs")
            os.makedirs(d, exist_ok=True)
            path = os.path.join(d, "startup-error.log")
            with open(path, "a", encoding="utf-8") as fp:
                fp.write("\n==== " + time.strftime("%Y-%m-%d %H:%M:%S") + " ====\n")
                fp.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
        except Exception:                              # noqa: BLE001
            path = "（日志没能写出来）"
        try:
            from visionapp.qtcompat import QApplication, QMessageBox

            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(None, "VisionApp 启动失败",
                                 f"{type(exc).__name__}: {exc}\n\n日志：{path}")
        except Exception:                              # noqa: BLE001
            pass
        raise


if __name__ == "__main__":
    raise SystemExit(_startup_guard())
