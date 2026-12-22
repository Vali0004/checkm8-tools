#!/usr/bin/env python3
# boot-pongo - boot PongoOS on an A8 device from DFU mode, without an Apple kernel
# Copyright (c) 2026 The PureDarwin Project, SPDX-License-Identifier: MIT
import argparse
import ctypes
import fcntl
import os
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

DFU, RECOVERY, PONGO = 0x1227, 0x1281, 0x4141

USBDEVFS_CONTROL = 0xC0185500
USBDEVFS_BULK = 0xC0185502
USBDEVFS_CLAIMINTERFACE = 0x8004550F
USBDEVFS_RESET = 0x5514

PONGO_SIZE = 0x100000
NOP, RET, MOV_X0_0 = 0xD503201F, 0xD65F03C0, 0xD2800000


def die(msg):
    sys.exit(f"boot-pongo: {msg}")


# usb

def find(pid):
    for d in Path("/sys/bus/usb/devices").iterdir():
        try:
            if (d / "idVendor").read_text().strip() != "05ac" or int((d / "idProduct").read_text(), 16) != pid:
                continue
            serial = (d / "serial").read_text() if (d / "serial").exists() else ""
            return int((d / "busnum").read_text()), int((d / "devnum").read_text()), serial
        except (OSError, ValueError):
            pass
    return None


# a new address means the device started something else, old is the find() result from before
def wait_for(pid, what, old=None, timeout=15.0, check=lambda serial: True):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        dev = find(pid)
        if dev and (old is None or dev[:2] != old[:2]) and check(dev[2]):
            time.sleep(0.5)
            return dev
        time.sleep(0.1)
    die(f"{what} did not show up")


class Usb:
    def __init__(self, dev):
        path = f"/dev/bus/usb/{dev[0]:03}/{dev[1]:03}"
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        except PermissionError:
            die(f"no access to {path}, use the udev module or run as root")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        os.close(self.fd)

    def control(self, kind, request, value=0, index=0, data=b"", timeout=1000):
        size = data if isinstance(data, int) else len(data)
        buf = ctypes.create_string_buffer(size or 1)
        if not isinstance(data, int):
            buf[:size] = data
        req = struct.pack("=BBHHHI4xQ", kind, request, value, index, size, timeout, ctypes.addressof(buf))
        done = fcntl.ioctl(self.fd, USBDEVFS_CONTROL, bytearray(req), True)
        return buf.raw[:done]

    def claim(self):
        fcntl.ioctl(self.fd, USBDEVFS_CLAIMINTERFACE, struct.pack("I", 0))

    def bulk(self, endpoint, data):
        for i in range(0, max(len(data), 1), 0x4000):
            chunk = data[i:i + 0x4000]
            buf = ctypes.create_string_buffer(chunk, len(chunk))
            req = struct.pack("=III4xQ", endpoint, len(chunk), 3000, ctypes.addressof(buf))
            if fcntl.ioctl(self.fd, USBDEVFS_BULK, bytearray(req), True) != len(chunk):
                die(f"upload stopped at {i:#x}")

    def reset(self):
        try:
            fcntl.ioctl(self.fd, USBDEVFS_RESET)
        except OSError:
            pass  # the device usually leaves before the reset returns


# images

def der(data, pos=0):
    size = data[pos + 1]
    pos += 2
    if size & 0x80:
        n = size & 0x7F
        size = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    return data[pos:pos + size], pos + size


def tlv(tag, body):
    size = len(body)
    if size < 0x80:
        return bytes([tag, size]) + body
    n = size.to_bytes((size.bit_length() + 7) // 8, "big")
    return bytes([tag, 0x80 | len(n)]) + n + body


def im4p_payload(path):
    body, _ = der(path.read_bytes())
    pos = 0
    for _ in range(4):
        item, pos = der(body, pos)
    return item


def img4(tag, payload, ticket):
    im4p = tlv(0x16, b"IM4P") + tlv(0x16, tag) + tlv(0x16, b"boot-pongo") + tlv(4, payload)
    return tlv(0x30, tlv(0x16, b"IMG4") + tlv(0x30, im4p) + tlv(0xA0, ticket))


# make the callback that checks each signed property accept all of them
def patch_iboot(image, name):
    data = bytearray(image)
    w = struct.unpack(f"<{len(data) // 4}I", data[:len(data) & ~3])
    hits = []
    for i in range(len(w) - 32):
        # the stack guard check before the return: ldur x8 ; nop ; nop ; ldr x9 ; cmp x9, x8 ; b.ne
        if (w[i] & 0xFFE00FFF == 0xF84003A8 and w[i + 1] == w[i + 2] == NOP and w[i + 3] & 0xFF00001F == 0x58000009
                and w[i + 4] == 0xEB08013F and w[i + 5] & 0xFF00001F == 0x54000001):
            body = {x & 0xFFFFFFE0 for x in w[max(0, i - 260):i]}
            # movs of the low halves of 'BORD' and 'ECID'
            if {0x52800000 | 0x5244 << 5, 0x52800000 | 0x4944 << 5} <= body:
                hits.append(i)
    if len(hits) != 1:
        die(f"found {len(hits)} places to patch in {name}, expected 1")
    i = hits[0]
    ret = next((j for j in range(i, i + 24) if w[j] == RET), None)
    if ret is None:
        die(f"no return after the check in {name}")
    # the return value is set after the guard check in iBEC, and before it in iBSS
    late = [j for j in range(i + 6, ret) if w[j] & 0xFFE0FFFF == 0xAA0003E0]
    struct.pack_into("<I", data, 4 * (late[0] if late else i + 1), MOV_X0_0)
    return bytes(data)


def segment(name, addr, size, filesize, prot):
    return struct.pack("<II16sQQQQIIII", 0x19, 72, name, addr, size, 0, filesize, prot, prot, 0, 0)


def thread(pc):
    return struct.pack("<IIII33QII", 5, 288, 6, 68, *[0] * 32, pc, 0, 0)


def macho(*cmds):
    return struct.pack("<8I", 0xFEEDFACF, 0x100000C, 0, 2, len(cmds), sum(map(len, cmds)), 1, 0) + b"".join(cmds)


# iBEC wants a kernel and a monitor, and starts the monitor at EL3 with the kernel entry at x0+0x28
# the monitor slot is too small for Pongo, so Pongo is the kernel and a stub monitor starts it
# to boot a kernel, Pongo goes back to EL3 and jumps to the address the stub left in x8
def wrap_pongo(pongo):
    if len(pongo) >= PONGO_SIZE:
        die("the PongoOS image is over 1 MB")
    base, offset = 0xFFFFFFF007004000, 0x4000
    size = offset + PONGO_SIZE
    kernel = macho(segment(b"__TEXT", base, size, size, 5), segment(b"__LAST", base + size, 0x4000, 0, 1),
                   thread(base + offset)).ljust(offset, b"\0") + pongo.ljust(PONGO_SIZE, b"\0")
    stub = struct.pack(
        "<30I",
        0xF9401401,              # ldr x1, [x0, #0x28]
        0x100001E8,              # adr x8, boot_kernel
        0xD2C00102, 0xF2A30002,  # mov x2, #0x818000000
        0x91440043,              # add x3, x2, #0x100000
        0xA8C11424,              # ldp x4, x5, [x1], #16
        0xA8811444,              # stp x4, x5, [x2], #16
        0xEB03005F, 0x54FFFFA3,  # cmp x2, x3 ; b.lo
        0xD5033F9F, 0xD508751F,  # dsb sy ; ic iallu
        0xD5033F9F, 0xD5033FDF,  # dsb sy ; isb
        0xD2C00102, 0xF2A30002,  # mov x2, #0x818000000
        0xD61F0040,              # br x2
        # boot_kernel: enter the kernel at EL1 with interrupts masked, x0 is still the monitor's
        0x10003E02, 0xD51EC002,  # adr x2, vectors ; msr vbar_el3, x2
        0xD51E115F,              # msr cptr_el3, xzr
        0xD2808602, 0xD51E1102,  # mov x2, #0x430 ; msr scr_el3, x2
        0xD28078A2, 0xD51E4002,  # mov x2, #0x3c5 ; msr spsr_el3, x2
        0xA9420400, 0xD51E4021,  # ldp x0, x1, [x0, #0x20] ; msr elr_el3, x1
        0xD5033F9F, 0xD508751F,  # dsb sy ; ic iallu
        0xD5033F9F, 0xD5033FDF,  # dsb sy ; isb
        0xD69F03E0)              # eret
    # EL3 vectors: hang, except for an smc from the kernel: x0 = 0x44504a50 runs the code at x1 at EL3, others get -1
    vectors = struct.pack("<I", 0x14000000).ljust(0x80, b"\0") * 8 + struct.pack(
        "<14I",
        0xD51ED049,              # msr tpidr_el3, x9
        0xD2894A09, 0xF2A88A09,  # mov x9, #0x44504a50
        0xEB09001F, 0xD53ED049,  # cmp x0, x9 ; mrs x9, tpidr_el3
        0x54000060,              # b.eq run
        0x92800000, 0xD69F03E0,  # mov x0, #-1 ; eret
        0xAA0103E0,              # run: mov x0, x1
        0xD5033F9F, 0xD508751F,  # dsb sy ; ic iallu
        0xD5033F9F, 0xD5033FDF,  # dsb sy ; isb
        0xD61F0000)              # br x0
    base = 0x4100000000
    monitor = macho(segment(b"__TEXT", base, 0x4000, 0x4000, 5), thread(base + 0x1000))
    monitor = (monitor.ljust(0x1000, b"\0") + stub.ljust(0x800, b"\0") + vectors).ljust(0x4000, b"\0")
    # iBEC looks for the monitor 0x1c bytes after the size in the fat header
    size = len(kernel) + 4
    size += -(0x1C + size) % 16
    fat = struct.pack(">7I", 0xCAFEBABE, 1, 0x100000C, 0, 0x20, size, 14).ljust(0x20, b"\0")
    return (fat + kernel).ljust(0x1C + size, b"\0") + monitor


# boot stages

def gaster(*args):
    r = subprocess.run(["gaster", *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if r.returncode:
        die(f"gaster {args[0]} failed: {(r.stdout.strip().splitlines() or ['no output'])[-1]}")


def dfu_send(dev, image):
    with Usb(dev) as usb:
        state = usb.control(0xA1, 3, data=6)[4]
        if state != 2:
            die(f"DFU is in state {state} instead of idle")
        for i in range(0, len(image), 0x800):
            usb.control(0x21, 1, data=image[i:i + 0x800])
        suffix = bytes.fromhex("ffffffffac05000155464410")
        usb.control(0x21, 1, data=suffix + (zlib.crc32(image + suffix) ^ 0xFFFFFFFF).to_bytes(4, "little"))
        usb.control(0x21, 1)
        for _ in range(3):
            usb.control(0xA1, 3, data=6)
        usb.reset()


def recovery_command(usb, cmd):
    usb.control(0x40, 0, data=cmd.encode() + b"\0", timeout=5000)


def recovery_upload(usb, image, name):
    usb.control(0x41, 0)
    usb.bulk(4, image)
    if len(image) % 512 == 0:
        usb.bulk(4, b"")
    time.sleep(0.3)
    recovery_command(usb, "getenv filesize")
    size = usb.control(0xC0, 0, data=0x100).split(b"\0")[0]
    if int(size or b"0", 0) != len(image):
        die(f"{name} was not received completely")


def boot(args):
    fw = args.firmware
    if fw is None or args.pongo is None:
        die("--firmware and --pongo are needed to boot")

    def one(pattern):
        files = sorted(fw.glob(pattern))
        if len(files) != 1:
            die(f"expected one {pattern} in {fw}, found {len(files)}")
        return files[0]

    ibss, ibec, tree, ticket = map(one, ("iBSS.*.im4p", "iBEC.*.im4p", "DeviceTree.*.im4p", "*.im4m"))
    ticket = ticket.read_bytes()
    kernel = img4(b"rkrn", wrap_pongo(args.pongo.read_bytes()), ticket)
    tree = img4(b"rdtr", im4p_payload(tree), ticket)

    dev = find(DFU)
    if not (dev and "SRTG" in dev[2]):
        print("Waiting for DFU mode, stop with Ctrl-C")
        dev = wait_for(DFU, "DFU mode", timeout=float("inf"), check=lambda s: "SRTG" in s)
    if "CPID:7000" not in dev[2]:
        die("this only supports the A8 (CPID 7000)")
    print("Running checkm8")
    gaster("pwn")
    for f in (ibss, ibec):
        if not f.with_suffix(".bin").exists():
            print(f"Decrypting {f.name}")
            gaster("decrypt", f, f.with_suffix(".bin"))
    images = [(n, img4(t, patch_iboot(f.with_suffix(".bin").read_bytes(), n), ticket))
              for n, t, f in (("iBSS", b"ibss", ibss), ("iBEC", b"ibec", ibec))]
    # pwn and decrypt leave DFU waiting for a reset
    gaster("reset")
    time.sleep(1)
    dev = wait_for(DFU, "pwned DFU mode", check=lambda s: "PWND" in s)

    print("Sending iBSS")
    dfu_send(dev, images[0][1])
    dev = wait_for(DFU, "iBSS", old=dev, check=lambda s: "SRTG" not in s)
    print("Sending iBEC")
    dfu_send(dev, images[1][1])
    dev = wait_for(RECOVERY, "iBEC")
    print("Sending PongoOS")
    time.sleep(0.5)
    with Usb(dev) as usb:
        usb.claim()
        recovery_upload(usb, tree, "the device tree")
        recovery_command(usb, "devicetree")
        time.sleep(0.3)
        recovery_upload(usb, kernel, "PongoOS")
        try:
            recovery_command(usb, "bootx")
        except OSError:
            pass  # iBEC does not answer once it boots
    wait_for(PONGO, "PongoOS")
    time.sleep(1)
    print("PongoOS is running")


# pongo shell

def pongo_read(usb):
    out = b""
    for _ in range(100):
        data = usb.control(0xA1, 1, data=0x1000)
        out += data
        if not data:
            if usb.control(0xA1, 2, data=1) != b"\1":
                break
            time.sleep(0.05)
    return out.decode(errors="replace")


def pongo_command(usb, cmd):
    usb.control(0x21, 4, 0xFFFF)
    usb.control(0x21, 3, data=cmd.encode() + b"\n")
    time.sleep(0.3)
    print(pongo_read(usb).rstrip().removesuffix("pongoOS>").rstrip())


def main():
    p = argparse.ArgumentParser(prog="boot-pongo", description="Boot PongoOS on an A8 device from DFU mode. "
                                "When PongoOS is already running, only load the modules and run the commands.")
    env = {k: Path(v) if (v := os.environ.get(k)) else None for k in ("PONGO_FIRMWARE", "PONGO_IMAGE")}
    p.add_argument("-f", "--firmware", type=Path, default=env["PONGO_FIRMWARE"],
                   help="folder with iBSS, iBEC and DeviceTree im4p files and an im4m ticket [$PONGO_FIRMWARE]")
    p.add_argument("-p", "--pongo", type=Path, default=env["PONGO_IMAGE"], help="Pongo.raw.bin [$PONGO_IMAGE]")
    p.add_argument("-m", "--module", type=Path, action="append", default=[], help="module to load, can be repeated")
    p.add_argument("-c", "--command", action="append", default=[], help="shell command to run, can be repeated")
    args = p.parse_args()
    sys.stdout.reconfigure(line_buffering=True)
    for f in filter(None, [args.pongo, *args.module]):
        if not f.is_file():
            die(f"{f} is not a file")
    if find(PONGO):
        print("PongoOS is already running")
    else:
        boot(args)
    with Usb(find(PONGO) or die("PongoOS went away")) as usb:
        usb.claim()
        pongo_read(usb)
        for module in args.module:
            data = module.read_bytes()
            usb.control(0x21, 1, data=struct.pack("<I", len(data)))
            usb.bulk(2, data)
            time.sleep(0.2)
            pongo_command(usb, "modload")
        for cmd in args.command:
            pongo_command(usb, cmd)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError as e:
        die(f"USB or file error: {e}")
