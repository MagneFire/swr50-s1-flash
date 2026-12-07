# Sony SmartWatch 3 (SWR50, tetra): restore partitions over S1

This kit writes stock SWR50 images to the watch through Sony's S1 service mode. It needs
neither Flashtool nor Sony's servers. Use it when `boot` is broken and fastboot and recovery no
longer work, for example after flashing an incompatible boot image. After writing the stock
`boot.sin`, the watch boots stock Wear OS 6.0.1 and fastboot works again.

## Contents

| File | What it is |
| --- | --- |
| `s1flash.py` | Uploads the service loader, then writes the given images |
| `s1flash-retry.sh` | Runs `s1flash.py` until it completes, prompting for a replug in between |
| `service-loader.sin` | Sony's signed S1 service loader for the BCM23550 (runs in RAM) |
| `images/boot.sin` | Stock M1D64T boot partition (kernel + ramdisk) |
| `images/recovery.sin` | Stock M1D64T recovery partition |
| `images/ramdump.sin` | Stock 4-byte ramdump partition, handy as a harmless test write |
| `SHA256SUMS` | Checksums of the above |

`s1flash.py` refuses any image whose SHA-256 it does not know. To allow another stock image
from the FTF, add its hash to `SINS` in the script. Do not add `partition*.sin`, `s1sbl.sin`,
`u-boot.sin`, `loader.sin` (the FTF one), `hwconf.sin` or `userdata.sin`.

The images come from `SWR50_M1D64T_1291-6001.ftf`. The service loader is not in any FTF. It was
part of an XperiFirm download from August 2024: 194,808 bytes, SIN type `0x20`, certificate
`S1_Loader`. The FTF's own `loader.sin` (104,248 bytes) is a partition image, and the ROM refuses
it with `ERR_CODE 0017`.

## Host

S1 mode is USB `0fce:adde`, one vendor interface with bulk endpoints 0x02 and 0x82.

- **Linux:** needs `libusb-1.0` and access to USB device `0fce:adde` (run as root, or add a udev
  rule).
- **macOS:** macOS does not finish enumerating the S1 device on its own (it stays
  `!registered`), so libusb never sees it. Use a Linux host instead.
- **Windows:** not covered. XFlasher can do the same with this service loader.

`s1flash.py` finds libusb by itself; set `LIBUSB=/path/to/libusb-1.0` if it does not.

## Entering S1 mode

u-boot enters S1 by itself at power-on when it sees USB power, then waits for a host. The screen
goes black. Plug the watch into the host at boot. The power-key menu reaches it
too: hold power until "Insert USB", then plug in.

An S1 session ends when the watch reboots. Each run needs a fresh session, so replug between runs.

## Steps

1. Mind the battery (see "Battery" below).
2. Start the retry loop with the images to write, normally just boot:

       ./s1flash-retry.sh images/boot.sin

3. Plug the watch in so it enters S1. The script:
   - reads the ROM greeting (`TYPE="S1_BOOT"`);
   - uploads `service-loader.sin` and waits for its `TYPE="S1_LOADER"` greeting;
   - writes each image: the SIN header (command 5), then the data in 512 KB chunks (command 6);
   - ends the session (command 4).
4. If an attempt stops (`STOPPED:` in `s1flash-<n>.log`, usually a reply that never comes), unplug
   the watch once it has been stuck for about 10 s, then plug it in again for the next attempt.
5. When it is done, the log ends with `<image> written` and `end session`. The last chunk takes
   several seconds, because the loader only replies once everything is on eMMC. The watch reboots.

Each attempt rewrites the image from the start. An interrupted attempt leaves that partition half
written, which the next attempt fixes; nothing else is touched.

To test the path without touching anything that matters, write `images/ramdump.sin` first.

## Battery

There is no reliable way to charge a watch whose `boot` is broken. u-boot and S1 have no
charging code of their own, and u-boot's charge mode boots the kernel from `boot`, so it fails
and powers off.

- Charge before experimenting, while `boot` still works (in the OS or charge mode).
- With a broken `boot`, keep S1 sessions short. A full boot write takes about 10 s once the
  loader runs; unplug between attempts.
- Once `boot` is restored, charge in the OS before doing anything else.
- As a last resort, charge the battery directly through the `VMBAT` and `GND` pads on the back
  of the main board.

## Known behaviour

- **The loader stops answering at random points.** Its USB wait loop checks a PMU status bit and
  halts if it reads 0, most likely a VBUS "power good" bit (inference). The screen stays on and
  USB goes dead until the watch is unplugged. A short cable may help; retrying works.
- **Late CRCs:** the loader sends each reply's CRC only after the next command arrives. The script
  drops it from the front of the next reply.
- **CRC convention:** S1 uses CRC-32 with initial value 0 and no final XOR, as XFlasher does.
  The device ignores CRCs (`IGNORE_CRC="HDR,DATA"`), but the script sends correct ones.
- **No partition image needed:** the loader reads the GPT from eMMC itself.
  `partition-image.sin` would rewrite the GPT if it differs from stock, so leave it out.
- **Flashtool does not work** on this watch: it sends the FTF partition image as the loader, and
  its device-info step reads phone TA units this watch lacks.

## After restoring boot

With a tetra kernel in `boot`, fastboot works again. Use the power-key menu (hold power until
"Insert USB", double-press without a cable, plug in, double-press) or `adb reboot bootloader`.

**Why an incompatible boot image breaks fastboot:** u-boot's fastboot copies the boot image's
appended device trees to the header's `second_addr` before its first USB poll. When `second_addr`
is 0 and the appended device tree blob is large, the copy never returns and the watch shows up on
USB without answering. Recovery also reads its device tree from `boot`. Building custom boot
images with `second_addr` set to `0x85f00000` (as stock does) avoids this.

## Protocol summary

- Command packet: 4-byte command, 4-byte flags, 4-byte length (big-endian), then 1 byte: the XOR
  of those 12 bytes plus 7. Then the data and a 4-byte CRC, each as its own bulk transfer.
- Flags: 3, or 7 when more data follows.
- Commands: 1 info, 4 end session, 5 SIN header, 6 SIN data, 7 last error, 9 open TA,
  10 close TA, 12 read TA.
- Replies have the same framing; flag bit 0 clear means an error.
- SIN v3 header length is the big-endian word at file offset 4; the data that follows is sent
  as is, including its MMCF/GPTP/ADDR block, which names the target partition by GUID.
