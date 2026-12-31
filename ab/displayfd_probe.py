"""How Xvfb writes its display number to -displayfd, and what it does when the reader has
closed the pipe before it has finished. argv: rounds, mode (once = one read, then close)."""
import os
import subprocess
import sys
import tempfile
import time

rounds, mode = int(sys.argv[1]), sys.argv[2]
short = died = 0
for i in range(rounds):
    said = tempfile.TemporaryFile()
    read, write = os.pipe()
    server = subprocess.Popen(["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x800x24", "-nolisten",
                               "tcp"], pass_fds=[write], stderr=said)
    os.close(write)
    if mode == "once":
        data = os.read(read, 16)
    else:
        data = b""
        while not data.endswith(b"\n"):
            more = os.read(read, 16)
            if not more:
                break
            data += more
    os.close(read)
    time.sleep(0.15)
    code = server.poll()
    if not data.endswith(b"\n"):
        short += 1
    if code is not None:
        died += 1
        size = os.fstat(said.fileno()).st_size
        wrote = os.pread(said.fileno(), 400, max(0, size - 400)).decode(errors="replace")
        if died <= 5:
            print(f"round {i}: read {data!r}; the server ended (exit code {code}) and wrote: "
                  f"{' '.join(wrote.split())}", flush=True)
    elif not data.endswith(b"\n") and short <= 5:
        print(f"round {i}: read {data!r}; the server is still running", flush=True)
    server.kill()
    server.wait()
    said.close()
print(f"END mode={mode} rounds={rounds} read_without_the_newline={short} server_ended={died}", flush=True)
