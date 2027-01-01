"""Puts the two-byte key fix into the RM-08 hand microphone, or takes it out again.
Needs read_mic.py in the same folder, and pyocd.

    py fix_mic.py status     only reads: says whether the mic is original or fixed
    py fix_mic.py fix        writes the fix
    py fix_mic.py restore    puts the original code back

It only ever erases and writes one 512-byte flash sector, 0x0400-0x05FF, which holds
the two bytes. It never erases the whole chip and never touches the first sector
(start-up and the chip's debug settings). It refuses unless the rest of the flash is
exactly the known firmware. A sector left damaged by a failed write is accepted, so
running it again repairs it.
"""
import argparse
import hashlib
import sys
import time

from pyocd.core import exceptions
from pyocd.core.helpers import ConnectHelper
from pyocd.core.session import Session

from read_mic import AP_CSW, AP_DRW, AP_TAR, DP_CTRL, ReadOnlySwd

SECTOR, SIZE, FLASH = 0x400, 0x200, 0x10000
REST_SHA256 = "943d6efa39dfee2df99d18695cbce74079b63cb4c1d214a64eb2b523bf803b03"
ORIGINAL = bytes.fromhex(
    "8243014b1a7070472004024000b5c0229178f8221140144a1278114313480a46e03a130001f094fc0e0a0e12161a1e1e"
    "1e080c1014181c1e0d4813e00d4811e00d480fe00d480de00d480be00d4809e00d4807e00d4805e00d4803e00d4801e0"
    "0d4800bf00bf00bd201c024040420f000090d003006cdc020048e80100366e010024f400001bb70000127a00808d5b00"
    "00093d00c0c62d0080841e0008b52c4800882c49884204da29480088401c284908802948007829490978884206d02748"
    "00782549087000202149088022480078002804d001281fd0022836d124e0684600f032fe002808d0684600f0fdfd6846"
    "00f088ff012019490870154800880a2809ddff21684641700021017000f07aff01201249087019e011484078012802d1"
    "02200e49087011e00d488078012804d100f0eefd00200949087005480088642802dd00200549087000e000bf00bf08bd"
    "30000020ffff00002e0000202f0000206401002010b501f00bf87d21c9000e480068fff7e3fd0446601e0c49884201d9"
    "01200ce0601e0a4948610321081f01f0edfb002006498861072008610020002801d000bffee710bd00000020ffffff00"
    "00e000e010b50b488088002803d1022100f068fa03e00221002000f06dfa05488088002804d003488088401e01498880"
    "10bd00001600002010b52848807900280fd10221012000f04dfa0121084600f0"
)
FIXED = ORIGINAL[:0xF4] + bytes.fromhex("0CE0") + ORIGINAL[0xF6:]

# flash_routine.s.txt, assembled. Runs in RAM.
ROUTINE = bytes.fromhex(
    "40273f0202373f040125f1223a6204223a607a601022fa6055227a60aa22ba600022d24302603a682a42fcd03d600022"
    "fa603e68042216400ed17a600024aa227a605522ba600a5d02553a682a42fcd03d60641c620af2d0f0223a62304600be"
)
RAM_CODE, RAM_DATA, RAM_END = 0x20000800, 0x20000A00, 0x20000C00
DHCSR, DCRSR, DCRDR, AIRCR = 0xE000EDF0, 0xE000EDF4, 0xE000EDF8, 0xE000ED0C
KEY = 0xA05F0000
HALT, HALT_QUIET, RUN_QUIET, LET_GO = KEY | 3, KEY | 0xB, KEY | 9, KEY
S_REGRDY, S_HALT, S_LOCKUP = 1 << 16, 1 << 17, 1 << 19


class Swd(ReadOnlySwd):
    def write(self, address, data):
        """RAM work area and the CPU's debug registers only, never flash."""
        in_ram = RAM_CODE <= address and address + len(data) <= RAM_END
        if not in_ram and not (address in (DHCSR, DCRSR, DCRDR, AIRCR) and len(data) == 4):
            raise RuntimeError(f"write to 0x{address:08X} refused")
        csw = self.probe.read_ap(AP_CSW)
        self._set_ap(AP_CSW, (csw & ~0x37) | 0x02)
        for i in range(0, len(data), 4):
            self._set_ap(AP_TAR, address + i)
            self.probe.write_ap(AP_DRW, int.from_bytes(data[i:i + 4], "little"))
        self.probe.read_dp(DP_CTRL)

    def write_word(self, address, value):
        self.write(address, value.to_bytes(4, "little"))

    def wait(self, bit, seconds):
        end = time.time() + seconds
        while True:
            value = self.word(DHCSR)
            if value & bit:
                return value
            if time.time() > end:
                raise RuntimeError("the chip did not answer in time")

    def set_reg(self, reg, value):
        self.write_word(DCRDR, value)
        self.write_word(DCRSR, 1 << 16 | reg)
        self.wait(S_REGRDY, 1)

    def get_reg(self, reg):
        self.write_word(DCRSR, reg)
        self.wait(S_REGRDY, 1)
        return self.word(DCRDR)

    def pause(self):
        self.write_word(DHCSR, HALT)
        self.wait(S_HALT, 1)
        self.write_word(DHCSR, HALT_QUIET)          # keep interrupts out

    def restart(self):
        self.write_word(DHCSR, LET_GO)
        try:
            self.write_word(AIRCR, 0x05FA0004)
        except exceptions.Error:
            pass                                    # the reset can cut the answer off

    def write_sector(self, data):
        if len(data) != SIZE:
            raise RuntimeError("wrong sector size")
        self.pause()
        self.write(RAM_CODE, ROUTINE)
        self.write(RAM_DATA, data)
        if self.read(RAM_CODE, len(ROUTINE)) != ROUTINE or self.read(RAM_DATA, SIZE) != data:
            raise RuntimeError("the chip's RAM did not take the data; flash not touched")
        for reg, value in ((0, SECTOR), (1, RAM_DATA), (13, RAM_END), (15, RAM_CODE),
                           (16, 0x01000000)):
            self.set_reg(reg, value)
        if self.get_reg(0) != SECTOR or self.get_reg(1) != RAM_DATA or self.get_reg(15) != RAM_CODE:
            raise RuntimeError("the chip's registers are not set; flash not touched")
        self.write_word(DHCSR, RUN_QUIET)
        time.sleep(0.05)
        state = self.wait(S_HALT | S_LOCKUP, 5)
        if state & S_LOCKUP:
            raise RuntimeError("the write routine crashed")
        if self.get_reg(15) != RAM_CODE + len(ROUTINE) - 2 or self.get_reg(0) != 0:
            raise RuntimeError("the chip reported a failed erase")


def read_flash(swd):
    first, second = swd.read(0, FLASH), swd.read(0, FLASH)
    if first != second:
        raise RuntimeError("two reads of the flash differ: weak connection or supply")
    return first


def state_of(flash):
    rest = flash[:SECTOR] + flash[SECTOR + SIZE:]
    if hashlib.sha256(rest).hexdigest() != REST_SHA256:
        return "unknown"
    sector = flash[SECTOR:SECTOR + SIZE]
    return {ORIGINAL: "original", FIXED: "fixed"}.get(sector, "damaged")


TEXT = {"original": "the ORIGINAL firmware", "fixed": "the FIXED firmware",
        "damaged": "a half-written sector (run fix or restore to repair it)",
        "unknown": "a firmware this tool doesn't know, so it won't write to it"}


def run(probe, action, khz=500, ask=input):
    Session(probe, options={"target_override": "cortex_m"})     # settings only
    swd = Swd(probe)
    probe.open()
    try:
        probe.set_clock(khz * 1000)
        idr = swd.connect()
        swd.power_up()
        print(f"Debug port ID 0x{idr:08X}")
        flash = read_flash(swd)
        state = state_of(flash)
        print(f"The microphone has {TEXT[state]}.")
        target = {"fix": "fixed", "restore": "original"}.get(action)
        if target is None or state == target:
            return state
        if state == "unknown":
            raise RuntimeError("nothing was written")
        name = f"mic-before-{time.strftime('%Y%m%d-%H%M%S')}.bin"
        with open(name, "xb") as f:
            f.write(flash)
        print(f"Saved what is in it now as {name}")
        print("The mic must be plugged into the radio, with the radio ON, until this ends.")
        if ask("Type WRITE to go ahead: ").strip() != "WRITE":
            print("Nothing was written.")
            return state
        want = FIXED if target == "fixed" else ORIGINAL
        for attempt in range(1, 4):
            try:
                swd.write_sector(want)
                state = state_of(read_flash(swd))
                problem = f"the flash now has {TEXT[state]}"
            except (exceptions.TransferError, RuntimeError) as error:
                state, problem = "damaged", str(error) or type(error).__name__
                swd._clear_errors()
            if state == target:
                swd.restart()
                print(f"Done. All 64 KB checked: the microphone has {TEXT[state]}.")
                print("Unplug the probe and the mic, then plug the mic back in.")
                return state
            print(f"Try {attempt} failed: {problem}")
        raise RuntimeError("not finished. Leave the wires on and run the same command again")
    finally:
        try:
            probe.disconnect()
        finally:
            probe.close()


def main():
    parser = argparse.ArgumentParser(description="Two-byte key fix for the RM-08 microphone")
    parser.add_argument("action", choices=("status", "fix", "restore"))
    parser.add_argument("--khz", type=int, default=500, help="SWD clock (default 500)")
    args = parser.parse_args()
    probe = ConnectHelper.choose_probe(blocking=False)
    if probe is None:
        sys.exit("No CMSIS-DAP probe found on USB.")
    print(f"Probe: {probe.description}")
    try:
        run(probe, args.action, args.khz)
    except (exceptions.Error, RuntimeError) as error:
        sys.exit(f"Stopped: {type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
