import sys, os
sys.path.insert(0, r"C:\Users\津达\Documents\deepseek-harness\default-workspace\vision-main-src\vision-main")
from visionapp.sources import open_source
print("opening...", flush=True)
src = open_source("mindvision", index=0)
try:
    src.open()
except Exception as e:
    print("OPEN FAIL:", type(e).__name__, e); sys.exit(1)
print("opened:", src.describe(), flush=True)
try:
    hwnd = src.show_vendor_setting_page(0)
    print("vendor page hwnd:", hwnd, flush=True)
    print("sdk hwnd:", (lambda: None)(), flush=True)
except Exception as e:
    import traceback; traceback.print_exc()
try:
    src.hide_vendor_setting_page()
    print("hidden")
except Exception as e:
    print("hide err", e)
src.close()
print("closed")
