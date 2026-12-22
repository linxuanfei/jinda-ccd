import sys, os, time, ctypes
from ctypes import wintypes
sys.path.insert(0, r"C:\Users\津达\Documents\deepseek-harness\default-workspace\vision-main-src\vision-main")
from visionapp.qtcompat import QApplication, QDialog
app = QApplication([])
from visionapp.sources import open_source
src = open_source("mindvision", index=0); src.open()
dlg = QDialog(); dlg.resize(900,820); dlg.show(); app.processEvents()
parent=int(dlg.winId())
hw=src.show_vendor_setting_page(parent)
print("returned hwnd:", hw, "parent:", parent, flush=True)
user32=ctypes.windll.user32
EnumProc=ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def cb(h,l):
    buf=ctypes.create_unicode_buffer(256); cls=ctypes.create_unicode_buffer(256)
    user32.GetWindowTextW(h,buf,256); user32.GetClassNameW(h,cls,256)
    r=wintypes.RECT(); user32.GetWindowRect(h,ctypes.byref(r))
    vis=user32.IsWindowVisible(h)
    print("child", h, ascii(buf.value), ascii(cls.value), "visible",vis, "rect", (r.left,r.top,r.right,r.bottom), flush=True)
    return True
for _ in range(5): app.processEvents(); time.sleep(0.05)
user32.EnumChildWindows(parent, EnumProc(cb), 0)
src.hide_vendor_setting_page(); dlg.close(); src.close(); print("done")
