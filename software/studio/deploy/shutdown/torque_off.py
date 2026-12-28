#!/usr/bin/python3
"""Release torque on all 15 servos during shutdown, then read it back.

Runs after robotd and Studio have stopped, so the serial bus is free.
"""
import json, os, select, subprocess, sys, termios, time
IDS = [10, 11, 12, 13, 14, 20, 21, 22, 23, 24, 30, 31, 32, 33, 34]
PORTS = ["/dev/ttyS2", "/dev/ttyCH343USB0"]
REPORT = "/var/lib/duck-shutdown/last.json"
TORQUE = 40

def packet(sid, inst, params):
    body = [sid, len(params) + 2, inst, *params]
    return bytes([0xFF, 0xFF, *body, ~sum(body) & 0xFF])

def sync_off(ids):
    return packet(0xFE, 0x83, [TORQUE, 1, *(b for i in ids for b in (i, 0))])

def open_port(path):
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    a = termios.tcgetattr(fd)
    a[0] = a[1] = a[3] = 0
    a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
    a[4] = a[5] = termios.B1000000
    termios.tcsetattr(fd, termios.TCSANOW, a)
    return fd

def read_torque(fd, sid, wait=0.03):
    termios.tcflush(fd, termios.TCIFLUSH)
    os.write(fd, packet(sid, 0x02, [TORQUE, 1]))
    buf, end = b"", time.monotonic() + wait
    while (left := end - time.monotonic()) > 0:
        if select.select([fd], [], [], left)[0]:
            buf += os.read(fd, 64)
            for k in range(len(buf) - 6):
                f = buf[k:k + 7]
                if f[:4] == bytes([0xFF, 0xFF, sid, 3]) and f[6] == ~sum(f[2:6]) & 0xFF:
                    return f[5]
    return None

def release(fd):
    todo, state = list(IDS), {}
    for _ in range(5):
        for _ in range(2):
            os.write(fd, sync_off(todo)); termios.tcdrain(fd); time.sleep(0.01)
        for sid in todo:
            v = read_torque(fd, sid)
            if v is not None:
                state[sid] = v
        todo = [i for i in IDS if state.get(i) != 0]
        if not todo:
            break
    return state, todo

def main():
    r = subprocess.run(["/usr/bin/systemctl", "is-system-running"], capture_output=True, text=True, timeout=5)
    if r.stdout.strip() != "stopping":
        print("System is not shutting down; servos left alone"); return 0
    out = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "uptime_s": round(time.monotonic()), "ports": {}}
    for path in PORTS:
        if not os.path.exists(path):
            continue
        try:
            fd = open_port(path)
            try:
                state, todo = release(fd)
            finally:
                os.close(fd)
            out["ports"][path] = {"torque": state, "unconfirmed": todo}
            print(f"{path}: torque off confirmed on {len(IDS) - len(todo)}/15, unconfirmed {todo}")
            if state:
                break
        except Exception as e:
            out["ports"][path] = {"error": str(e)}; print(path, e)
    try:
        jobs = subprocess.run(["/usr/bin/systemctl", "list-jobs", "--no-legend", "--no-pager"],
                              capture_output=True, text=True, timeout=5).stdout
        out["jobs_still_running"] = [l.split()[1] for l in jobs.splitlines() if l.split()[-1:] == ["running"]]
    except Exception:
        pass
    with open(REPORT, "w") as f:
        json.dump(out, f, indent=1); f.flush(); os.fsync(f.fileno())
    os.chmod(REPORT, 0o644)
    return 0

if __name__ == "__main__":
    sys.exit(main())
