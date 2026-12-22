import sys, os, time, ctypes
from ctypes import wintypes
sys.path.insert(0, r"C:\Users\津达\Documents\deepseek-harness\default-workspace\vision-main-src\vision-main")
from visionapp.qtcompat import QApplication, QDialog
app = QApplication([])
from visionapp.sources import open_source
src = open_source("mindvision", index=0); src.open()
dlg = QDialog(); dlg.resize(900,820); dlg.show(); app.processEvents()
hw=src.show_vendor_setting_page(int(dlg.winId()))
print("hwnd return", hw, flush=True)
user32=ctypes.windll.user32; pid=os.getpid()
EnumProc=ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
def cb(h,l):
    p=wintypes.DWORD(); user32.GetWindowThreadProcessId(h,ctypes.byref(p))
    if p.value==pid:
        b=ctypes.create_unicode_buffer(256); c=ctypes.create_unicode_buffer(128)
        user32.GetWindowTextW(h,b,256); user32.GetClassNameW(h,c,128)
        print("win",h,ascii(b.value),ascii(c.value),"visible",user32.IsWindowVisible(h),flush=True)
    return True
for _ in range(10): app.processEvents(); time.sleep(0.05)
user32.EnumWindows(EnumProc(cb),0)
src.hide_vendor_setting_page(); dlg.close(); src.close()
