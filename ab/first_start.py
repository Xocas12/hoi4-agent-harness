"""How long openbox takes to name itself on a fresh Xvfb (throwaway, #1327)."""
import os
import subprocess
import time

from hoi4_harness.plat import x11

read, write = os.pipe()
server = subprocess.Popen(["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
                          pass_fds=[write], stderr=subprocess.DEVNULL)
os.close(write)
display = ":" + os.read(read, 16).decode().strip()
backend = x11.X11(display)
began = time.monotonic()
manager = subprocess.Popen(["openbox"], env=dict(os.environ, DISPLAY=display),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
named = None
while time.monotonic() - began < 30:
    if backend.prop(backend.root, "_NET_SUPPORTING_WM_CHECK"):
        named = time.monotonic() - began
        break
    time.sleep(0.005)
print(f"openbox named itself after {named:.3f} s" if named else "openbox did not name itself in 30 s")
backend.close()
manager.kill()
server.kill()
