"""Read-only look at the RM-08 hand microphone's CMS32L032 over SWD.

    pip install pyocd
    python read_mic.py id      chip and debug port IDs only
    python read_mic.py check   IDs, then the two protection bytes
    python read_mic.py dump    IDs, protection bytes, then saves the firmware

Add --power-up to any of them if no chip is found: start it with the mic
unpowered, then power the mic. It catches the chip as it starts and pauses it,
in case the mic's own firmware switches SWD off.

Works with any CMSIS-DAP probe. It never erases, programs, unlocks or resets
the chip, and never writes to its flash or RAM. It writes the debug port's own
registers (power-up request, address, access size) and, with --power-up only,
the CPU's halt register. The pause ends when the tool finishes or the mic is
unplugged.
"""
import argparse
import sys
import time
import zlib

from pyocd.core import exceptions
from pyocd.core.helpers import ConnectHelper
from pyocd.core.session import Session
from pyocd.coresight.dap import DPConnector
from pyocd.probe.debug_probe import DebugProbe

DP_ABORT, DP_CTRL, DP_SELECT = 0x0, 0x4, 0x8
AP_CSW, AP_TAR, AP_DRW, AP_IDR = 0x00, 0x04, 0x0C, 0xFC
CODE = (0x00000000, 0x10000)
DATA = (0x00500000, 0x600)      # size from the sister chip CMS32L051
DHCSR = 0xE000EDF0              # the CPU's halt register
HALT, RUN = 0xA05F0003, 0xA05F0000
BLOCK = 0x400                   # the address counter may wrap at 1 KB


class ReadOnlySwd:
    def __init__(self, probe):
        self.probe = probe

    def connect(self):
        self.probe.connect(DebugProbe.Protocol.SWD)
        return self._dp_id()

    def _dp_id(self):
        dp = DPConnector(self.probe)
        dp.connect()
        return dp.idr.idr

    def catch(self, seconds):
        """Keep trying until the chip answers, then pause it at once."""
        self.probe.connect(DebugProbe.Protocol.SWD)
        end = time.time() + seconds
        while True:
            try:
                idr = self._dp_id()
                self.power_up()
                self._set_cpu(HALT)
                return idr
            except (exceptions.TransferError, RuntimeError):
                if time.time() > end:
                    raise RuntimeError(f"no chip answered in {seconds} seconds") from None

    def let_run(self):
        self._set_cpu(RUN)

    def _set_cpu(self, value):
        """The only place that writes through the memory port: DHCSR, nothing else."""
        if value not in (HALT, RUN):
            raise RuntimeError("write refused")
        csw = self.probe.read_ap(AP_CSW)
        self._set_ap(AP_CSW, (csw & ~0x37) | 0x02)       # 32 bit, no increment
        self._set_ap(AP_TAR, DHCSR)
        self.probe.write_ap(AP_DRW, value)
        self.probe.read_dp(DP_CTRL)

    def power_up(self):
        self._clear_errors()
        self.probe.write_dp(DP_SELECT, 0)
        self.probe.write_dp(DP_CTRL, 0x50000000)
        end = time.time() + 1
        while (self.probe.read_dp(DP_CTRL) & 0xA0000000) != 0xA0000000:
            if time.time() > end:
                raise RuntimeError("the chip did not power up its debug port")

    def ap_idr(self):
        self.probe.write_dp(DP_SELECT, AP_IDR & 0xF0)
        value = self.probe.read_ap(AP_IDR & 0x0F)
        self.probe.write_dp(DP_SELECT, 0)
        return value

    def _set_ap(self, reg, value):
        # AP_DRW is the memory data register: writing it would write the chip.
        if reg not in (AP_CSW, AP_TAR):
            raise RuntimeError("write refused")
        self.probe.write_ap(reg, value)

    def _clear_errors(self):
        self.probe.write_dp(DP_ABORT, 0x1E)

    def read(self, address, length):
        """Whole words; address must be on a word boundary."""
        out = bytearray()
        try:
            csw = self.probe.read_ap(AP_CSW)
            self._set_ap(AP_CSW, (csw & ~0x37) | 0x12)   # 32 bit, auto increment
            while len(out) < length:
                here = address + len(out)
                size = min(BLOCK - here % BLOCK, length - len(out))
                self._set_ap(AP_TAR, here)
                for word in self.probe.read_ap_multiple(AP_DRW, size // 4):
                    out += word.to_bytes(4, "little")
            self.probe.read_dp(DP_CTRL)                  # shows a late error
        except exceptions.TransferError:
            self._clear_errors()
            raise
        return bytes(out)

    def word(self, address):
        return int.from_bytes(self.read(address, 4), "little")


def try_word(swd, address):
    try:
        return swd.word(address)
    except exceptions.TransferError as error:
        print(f"  0x{address:08X}: read refused ({type(error).__name__})")
        return None


def save(swd, name, address, length):
    try:
        first = swd.read(address, length)
        second = swd.read(address, length)
    except exceptions.TransferError as error:
        print(f"{name}: read refused ({type(error).__name__}), nothing saved")
        return False
    if first != second:
        print(f"{name}: two reads differ, nothing saved. Try --khz 100")
        return False
    if len(set(first)) == 1:
        print(f"{name}: every byte is 0x{first[0]:02X} (blank or protected), nothing saved")
        return False
    with open(name, "xb") as f:
        f.write(first)
    print(f"{name}: {length} bytes saved, two reads agree, CRC32 {zlib.crc32(first):08X}")
    return True


def run(probe, action, khz, wait=0):
    # The session only holds pyOCD's settings. It is never opened, because that
    # would run pyOCD's own set-up of the chip.
    Session(probe, options={"target_override": "cortex_m"})
    swd = ReadOnlySwd(probe)
    paused = False
    probe.open()
    try:
        probe.set_clock(khz * 1000)
        if wait:
            print(f"Power the mic now (waiting up to {wait} seconds) ...")
            idr = swd.catch(wait)
            paused = True
        else:
            idr = swd.connect()
            swd.power_up()
        print(f"Debug port ID  0x{idr:08X}")
        print(f"Memory port ID 0x{swd.ap_idr():08X}")
        cpuid = try_word(swd, 0xE000ED00)
        if cpuid is not None:
            m0 = " (Cortex-M0+)" if cpuid & 0xFF00FFF0 == 0x4100C660 else ""
            print(f"CPU ID         0x{cpuid:08X}{m0}")
        if action == "id":
            return
        print("Protection bytes (addresses from the CMS32L051 manual):")
        for address, shift in ((0x000000C0, 24), (0x00500004, 0)):
            value = try_word(swd, address)
            if value is not None:
                print(f"  0x{address + shift // 8:08X}: {value >> shift & 0xFF:02X}")
        if action == "check":
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        save(swd, f"mic-code-{stamp}.bin", *CODE)
        save(swd, f"mic-data-{stamp}.bin", *DATA)
    finally:
        if paused:
            try:
                swd.let_run()
            except exceptions.Error:
                print("Unplug the mic and plug it back in to restart it.")
        try:
            probe.disconnect()
        finally:
            probe.close()


def main():
    parser = argparse.ArgumentParser(description="Read-only SWD tool for the RM-08 microphone")
    parser.add_argument("action", choices=("id", "check", "dump"))
    parser.add_argument("--khz", type=int, default=500, help="SWD clock (default 500)")
    parser.add_argument("--power-up", action="store_true",
                        help="catch the chip as the mic is powered, and pause it")
    args = parser.parse_args()
    probe = ConnectHelper.choose_probe(blocking=False)
    if probe is None:
        sys.exit("No CMSIS-DAP probe found on USB.")
    print(f"Probe: {probe.description}")
    try:
        run(probe, args.action, args.khz, 60 if args.power_up else 0)
    except (exceptions.Error, RuntimeError) as error:
        sys.exit(f"Stopped: {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
