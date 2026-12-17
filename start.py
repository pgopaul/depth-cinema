"""Opens Depth Cinema. If it cannot start, says why in a window instead of failing silently."""
import ctypes
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import app
    app.main()
except Exception:
    why = traceback.format_exc()
    if sys.platform == "win32":
        ctypes.windll.user32.MessageBoxW(0, "Depth Cinema could not start.\n\n" + why[-900:], "Depth Cinema", 0x10)
    else:
        print(why)
    sys.exit(1)
