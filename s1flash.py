#!/usr/bin/env python3
import ctypes, ctypes.util, hashlib, os, struct, sys, time, zlib

LOADER_SHA256 = "7fa819d44bcb9d08d44993bb550c04b12d462af7a444df306fd4875787c60cce"
LOADER_HEADER = 0x408
SINS = {
    "1c31a2f523d3b2f13647ce838404cd8833e6e666254463f9f358d303aa72dd7e": "boot.sin",
    "e120fff9452b2f9225e9cfa33b0f6de26a6b565684532612e1218fe37eb97120": "ramdump.sin",
    "73b513f309bd130f17b789e6e314a361f63640eaaadb9ceec06e02bcaadb5dce": "recovery.sin",
}
HERE = os.path.dirname(os.path.abspath(__file__))


def find_libusb():
    for name in (os.environ.get("LIBUSB"), ctypes.util.find_library("usb-1.0"),
                 "/opt/homebrew/lib/libusb-1.0.0.dylib", "/usr/local/lib/libusb-1.0.0.dylib",
                 "libusb-1.0.so.0"):
        if name:
            try:
                return ctypes.CDLL(name)
            except OSError:
                pass
    sys.exit("libusb-1.0 not found; install it or set LIBUSB to its path")


lib = find_libusb()
lib.libusb_init.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
lib.libusb_open_device_with_vid_pid.restype = ctypes.c_void_p
lib.libusb_open_device_with_vid_pid.argtypes = [ctypes.c_void_p, ctypes.c_uint16, ctypes.c_uint16]
lib.libusb_claim_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.libusb_release_interface.argtypes = [ctypes.c_void_p, ctypes.c_int]
lib.libusb_close.argtypes = [ctypes.c_void_p]
lib.libusb_bulk_transfer.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_char_p, ctypes.c_int,
                                     ctypes.POINTER(ctypes.c_int), ctypes.c_uint]
lib.libusb_error_name.restype = ctypes.c_char_p
T0 = time.time()


class Fail(Exception):
    pass


def log(msg):
    print("%7.3f %s" % (time.time() - T0, msg), flush=True)


def s1crc(data):
    return struct.pack(">I", (zlib.crc32(data, 0xffffffff) ^ 0xffffffff) & 0xffffffff)


def err(r):
    return lib.libusb_error_name(r).decode()


def write(h, data, what):
    n = ctypes.c_int(0)
    buf = ctypes.create_string_buffer(data, len(data))
    r = lib.libusb_bulk_transfer(h, 0x02, buf, len(data), ctypes.byref(n), 30000)
    if r != 0 or n.value != len(data):
        raise Fail("OUT %s: %s, %d of %d sent" % (what, err(r), n.value, len(data)))


def read(h, timeout_ms):
    n = ctypes.c_int(0)
    buf = ctypes.create_string_buffer(65536)
    r = lib.libusb_bulk_transfer(h, 0x82, buf, 65536, ctypes.byref(n), timeout_ms)
    return r, buf.raw[:n.value]


PENDING = {"crc": None, "buf": b""}


def reply(h, what, timeout_ms=60000, expect=None, check=True):
    got = PENDING["buf"]
    PENDING["buf"] = b""
    while True:
        n = len(PENDING["crc"]) if PENDING["crc"] is not None else 0
        if n and len(got) >= n:
            if got[:n] == PENDING["crc"]:
                log("    (late CRC of the previous reply dropped)")
                got = got[n:]
            PENDING["crc"] = None
        if PENDING["crc"] is None and len(got) >= 13:
            cmd, flags, length = struct.unpack(">III", got[:12])
            if len(got) >= 13 + length:
                break
        r, d = read(h, timeout_ms)
        got += d
        if r != 0:
            raise Fail("%s: no complete reply (%s, %d bytes: %s)" % (what, err(r), len(got), got[:64].hex()))
    data = got[13:13 + length]
    rest = got[13 + length:]
    crc = s1crc(data)
    if rest[:4] == crc:
        rest = rest[4:]
    elif crc.startswith(rest):
        PENDING["crc"] = crc[len(rest):] if rest else crc
        rest = b""
    PENDING["buf"] = rest
    text = data.decode("latin-1").rstrip("\0")
    log("%s -> cmd=%d flags=%d len=%d %s" % (what, cmd, flags, length, text[:300]))
    if expect is not None and cmd != expect:
        raise Fail("%s: reply for cmd %d, expected %d" % (what, cmd, expect))
    if check and (not flags & 1 or "ERR_SEVERITY" in text and 'ERR_SEVERITY="NONE"' not in text):
        raise Fail("%s refused: flags=%d %s" % (what, flags, text))
    return text, flags


def send(h, cmd, data, ongoing, what, timeout_ms=60000, check=True):
    hdr = struct.pack(">III", cmd, 7 if ongoing else 3, len(data))
    ck = 0
    for b in hdr:
        ck ^= b
    write(h, hdr + bytes([(ck + 7) & 0xff]), what + " header")
    if data:
        write(h, data, what + " data")
    write(h, s1crc(data), what + " crc")
    return reply(h, what, timeout_ms, expect=cmd, check=check)


def last_error(h):
    try:
        text, _ = send(h, 7, b"", False, "get last error", 10000, check=False)
        return text
    except Fail as e:
        return "(no last error: %s)" % e


def prop(text, key):
    i = text.find(key + '="')
    return None if i < 0 else text[i + len(key) + 2:text.index('"', i + len(key) + 2)]


def write_sin(h, name, image, chunk):
    header = struct.unpack(">I", image[4:8])[0]
    send(h, 5, image[:header], False, name + " header")
    payload = image[header:]
    n = (len(payload) + chunk - 1) // chunk
    for i, off in enumerate(range(0, len(payload), chunk)):
        part = payload[off:off + chunk]
        last = i == n - 1
        send(h, 6, part, not last, "%s data %d/%d" % (name, i + 1, n), 600000)
    log("%s written" % name)


def main():
    args = sys.argv[1:]
    chunk_override = None
    if "--chunk" in args:
        i = args.index("--chunk")
        chunk_override = int(args[i + 1], 0)
        del args[i:i + 2]
        if not 0 < chunk_override <= 0x80000 or chunk_override % 512:
            sys.exit("--chunk must be a multiple of 512 up to 0x80000")
    loader_path = os.path.join(HERE, "service-loader.sin")
    if "--loader" in args:
        i = args.index("--loader")
        loader_path = args[i + 1]
        del args[i:i + 2]
    if not args or args[0] != "--write" or len(args) < 2:
        sys.exit("usage: s1flash.py [--loader FILE] [--chunk N] --write <image.sin>...")
    sys.argv = [sys.argv[0], loader_path, "--write"] + args[1:]
    loader = open(sys.argv[1], "rb").read()
    if hashlib.sha256(loader).hexdigest() != LOADER_SHA256:
        sys.exit("loader is not the verified service loader")
    images = []
    for path in sys.argv[3:]:
        image = open(path, "rb").read()
        name = SINS.get(hashlib.sha256(image).hexdigest())
        if name is None:
            sys.exit("%s is not one of the verified stock SWR50 M1D64T images" % path)
        images.append((name, image))
    ctx = ctypes.c_void_p()
    lib.libusb_init(ctypes.byref(ctx))
    h = None
    log("waiting for 0fce:adde")
    while not h:
        h = lib.libusb_open_device_with_vid_pid(ctx, 0x0fce, 0xadde)
        if not h:
            time.sleep(0.2)
    log("claim -> %s" % err(lib.libusb_claim_interface(h, 0)))
    try:
        rom, _ = reply(h, "ROM greeting", 15000)
        if prop(rom, "TYPE") != "S1_BOOT":
            raise Fail("not a fresh S1_BOOT session")
        send(h, 5, loader[:LOADER_HEADER], False, "loader header")
        send(h, 6, loader[LOADER_HEADER:], False, "loader data")
        info, _ = reply(h, "loader greeting", 10000)
        if prop(info, "TYPE") != "S1_LOADER":
            raise Fail("loader did not start")
        chunk = int(prop(info, "MAX_PKT_SZ") or "80000", 16)
        if chunk_override:
            chunk = min(chunk, chunk_override)
        log("chunk size 0x%x" % chunk)
        for name, image in images:
            write_sin(h, name, image, chunk)
        try:
            send(h, 4, bytes([1]), False, "end session", 10000, check=False)
        except Fail as e:
            log("end session: %s (ignored)" % e)
    except Fail as e:
        log("STOPPED: %s" % e)
        if "no complete reply" not in str(e):
            log("last error: %s" % last_error(h))
        sys.exit(1)
    finally:
        lib.libusb_release_interface(h, 0)
        lib.libusb_close(h)


main()
