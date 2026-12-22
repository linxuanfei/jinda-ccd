import sys, os, time
sys.path.insert(0, r"C:\Users\津达\Documents\deepseek-harness\default-workspace\vision-main-src\vision-main")
from visionapp.qtcompat import QApplication, QDialog
app = QApplication([])
from visionapp.sources import open_source
src = open_source("mindvision", index=0)
src.open()
print("opened", flush=True)
dlg = QDialog(); dlg.setWindowTitle("vendor test"); dlg.resize(900, 820); dlg.show()
app.processEvents()
print("dlg winId", int(dlg.winId()), flush=True)
try:
    hwnd = src.show_vendor_setting_page(int(dlg.winId()))
    print("vendor hwnd:", hwnd, flush=True)
    t=time.time()
    while time.time()-t < 3: app.processEvents(); time.sleep(0.05)
    print("after events hwnd:", src.show_vendor_setting_page(int(dlg.winId())), flush=True)
except Exception as e:
    import traceback; traceback.print_exc()
try: src.hide_vendor_setting_page()
except Exception: pass
dlg.close(); src.close(); print("done")
