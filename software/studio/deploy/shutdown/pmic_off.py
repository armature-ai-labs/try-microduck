#!/usr/bin/python3
"""Last step of power-off: tell the RK817 power chip to cut its outputs.

The Armbian 6.1 vendor kernel omits this for RK817 (fix: armbian/linux-rockchip
PR 565). systemd runs this after filesystems are unmounted or read-only.
Usage: poweroff | halt  -> switch off;  --check -> read only;  anything else -> nothing.
"""
import fcntl, os, sys, time
BUS, ADDR, I2C_SLAVE_FORCE = "/dev/i2c-0", 0x20, 0x0706
ID_MSB, ID_LSB = 0xED, 0xEE
SYS_CFG3, DEV_OFF = 0xF4, 0x01
INT_MSK0, RTC_INT = 0xF9, 0x0F

def rd(fd, reg):
    os.write(fd, bytes([reg])); return os.read(fd, 1)[0]

def update(fd, reg, mask, val):
    os.write(fd, bytes([reg, (rd(fd, reg) & ~mask & 0xFF) | val]))

def main(mode):
    if mode not in ("poweroff", "halt", "--check"):
        return 0
    with open("/sys/bus/i2c/devices/0-0020/name") as f:
        if f.read().strip() != "rk817":
            print("Not an RK817 board; nothing done"); return 1
    fd = os.open(BUS, os.O_RDWR)
    fcntl.ioctl(fd, I2C_SLAVE_FORCE, ADDR)
    chip = (rd(fd, ID_MSB) << 8 | rd(fd, ID_LSB)) & 0xFFF0
    if chip != 0x8170:
        print(f"Unexpected chip id {chip:#06x}; nothing done"); return 1
    if mode == "--check":
        print(f"RK817 found, id {chip:#06x}, SYS_CFG3={rd(fd, SYS_CFG3):#04x}"); return 0
    os.sync()
    time.sleep(0.5)
    update(fd, INT_MSK0, 0x60, 0x60)     # mask RTC interrupts, as the kernel does
    update(fd, RTC_INT, 0x0C, 0x00)
    update(fd, SYS_CFG3, DEV_OFF, DEV_OFF)
    time.sleep(2)                        # not reached if the chip switched off
    return 1

if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
    except Exception as e:               # never block the normal power-off
        print("pmic_off:", e); sys.exit(1)
