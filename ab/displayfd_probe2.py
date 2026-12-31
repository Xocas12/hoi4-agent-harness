"""How many writes Xvfb makes to -displayfd, and what it does when one of them fails."""
import fcntl
import os
import socket
import subprocess
import tempfile
import time

ARGS = ["-screen", "0", "1280x800x24", "-nolisten", "tcp"]


def tail(said):
    size = os.fstat(said.fileno()).st_size
    return " ".join(os.pread(said.fileno(), 500, max(0, size - 500)).decode(errors="replace").split())


def ended(server, seconds=5.0):
    end = time.monotonic() + seconds
    while server.poll() is None and time.monotonic() < end:
        time.sleep(0.02)
    return server.poll()


# A: each write to a SOCK_SEQPACKET socket is one packet.
ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
said = tempfile.TemporaryFile()
server = subprocess.Popen(["Xvfb", "-displayfd", str(theirs.fileno()), *ARGS], pass_fds=[theirs.fileno()],
                          stderr=said)
theirs.close()
ours.settimeout(10)
packets = []
while True:
    packet = ours.recv(64)
    if not packet:
        break
    packets.append(packet)
print(f"A packets written to -displayfd: {packets!r}", flush=True)
server.kill()
server.wait()

# B: the reader has gone before the first write.
said = tempfile.TemporaryFile()
read, write = os.pipe()
os.close(read)
server = subprocess.Popen(["Xvfb", "-displayfd", str(write), *ARGS], pass_fds=[write], stderr=said)
os.close(write)
print(f"B reader gone before the first write: exit code {ended(server)}; wrote: {tail(said)}", flush=True)
server.kill()
server.wait()

# C: the first write fits and the second does not (a pipe that does not block, one byte free).
said = tempfile.TemporaryFile()
read, write = os.pipe()
fcntl.fcntl(write, fcntl.F_SETFL, fcntl.fcntl(write, fcntl.F_GETFL) | os.O_NONBLOCK)
size = fcntl.fcntl(write, 1032)      # F_GETPIPE_SZ
os.write(write, b"x" * (size - 1))
server = subprocess.Popen(["Xvfb", "-displayfd", str(write), *ARGS], pass_fds=[write], stderr=said)
os.close(write)
code = ended(server)
os.set_blocking(read, False)
data = b""
while True:
    try:
        more = os.read(read, 65536)
    except BlockingIOError:
        break
    if not more:
        break
    data += more
print(f"C second write fails: exit code {code}; after the {size - 1} filler bytes the pipe holds "
      f"{data[size - 1:]!r}; wrote: {tail(said)}", flush=True)
server.kill()
server.wait()
