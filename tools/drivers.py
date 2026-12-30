"""Host-side helpers for the example programs: how words pushed to / popped
from an engine's FIFOs are encoded. Shared by the tests and the loaders."""

# ---- uart_tx / uart_rx
def uart_tx_word(byte: int) -> int:
    return byte & 0xFF


def uart_rx_byte(word: int) -> int:
    return (word >> 24) & 0xFF


# ---- spi_ctrl: header (bits - 1) then one word per byte, byte in [31:24]
def spi_frame(data: list[int]) -> list[int]:
    return [len(data) * 8 - 1] + [(b & 0xFF) << 24 for b in data]


def spi_rx_byte(word: int) -> int:
    return word & 0xFF


# ---- i2c_ctrl
I2C_START = 0x8000_0000
I2C_STOP = 0xC000_0000


def i2c_write(byte: int) -> int:
    """Send `byte`, release SDA for the target's ACK. Bits are inverted (1 = pull low)."""
    return ((~byte & 0xFF) << 1) << 22


def i2c_read(ack: bool) -> int:
    """Release SDA for 8 bits (the target drives), then ACK (pull low) or NACK."""
    return (1 if ack else 0) << 22


def i2c_result(word: int) -> tuple[int, bool]:
    """(byte seen on SDA, acked?) from a pushed 9-bit result."""
    return (word >> 1) & 0xFF, (word & 1) == 0


# ---- i2c_target: the engine pushes one word per event and takes one word in reply
def i2ct_address(addr7: int) -> int:
    """Value for the engine's Y register: the 7-bit address to answer to.
    Write it after starting the engine (a restart clears Y)."""
    assert 0 <= addr7 < 128
    return addr7 << 25 | 1 << 1


def i2ct_event(word: int) -> tuple[str, int, bool]:
    """("read" | "write", address, True) when the controller has addressed us, or
    ("byte", value on SDA, acked?) after each byte."""
    if word & 0x200:
        return ("read" if word & 1 else "write"), (word >> 1) & 0x7F, True
    return "byte", (word >> 1) & 0xFF, (word & 1) == 0


def i2ct_receive(ack: bool = True) -> int:
    """Reply: take the next byte from the controller, then ACK or NACK it.
    (With ack=False this is also the reply when nothing more is expected.)"""
    return (1 if ack else 0) << 23


def i2ct_send(byte: int) -> int:
    """Reply: send `byte` to the controller. Bits are inverted (1 = pull low)."""
    return ((~byte & 0xFF) << 1) << 23


# ---- ws2812
def ws2812_word(r: int, g: int, b: int) -> int:
    return (g & 0xFF) << 24 | (r & 0xFF) << 16 | (b & 0xFF) << 8


# ---- spi_target
def spi_target_reply(byte: int) -> int:
    return (byte & 0xFF) << 24


# ---- jtag: header (cycles - 1), then (TMS, TDI) pairs, 16 per word, LSB first
def jtag_words(tms: list[int], tdi: list[int]) -> list[int]:
    assert len(tms) == len(tdi) and tms, "one TMS and one TDI bit per TCK cycle"
    words = [len(tms) - 1]
    for i in range(0, len(tms), 16):
        w = 0
        for j, (m, d) in enumerate(zip(tms[i:i + 16], tdi[i:i + 16])):
            w |= (m & 1) << (2 * j) | (d & 1) << (2 * j + 1)
        words.append(w)
    return words


def jtag_result_words(cycles: int) -> int:
    """How many words the program pushes for a scan of `cycles` TCK cycles."""
    return cycles // 32 + 1


def jtag_tdo(words: list[int], cycles: int) -> list[int]:
    """TDO bit of every cycle (sampled as TCK rose), from the pushed words."""
    assert len(words) == jtag_result_words(cycles)
    bits = []
    for w in words[:-1]:
        bits += [(w >> i) & 1 for i in range(32)]
    rest = cycles % 32
    last = words[-1] >> (32 - rest) if rest else 0
    bits += [(last >> i) & 1 for i in range(rest)]
    return bits


def jtag_shift(tms_path: str, tdi: list[int] | None = None) -> tuple[list[int], list[int]]:
    """TMS/TDI lists from a TMS string like '11111' + '0100' (TDI 0 unless given)."""
    tms = [int(c) for c in tms_path]
    return tms, (tdi if tdi is not None else [0] * len(tms))


# ---- swd: one header word per phase (bit 0: 1 = drive, 0 = read; [31:1] = cycles - 1)
def _bits_to_words(bits: list[int]) -> list[int]:
    return [sum((b & 1) << j for j, b in enumerate(bits[i:i + 32])) for i in range(0, len(bits), 32)]


def swd_drive(bits: list[int]) -> list[int]:
    """Words for a phase where the host drives `bits` (first bit first)."""
    assert bits
    return [(len(bits) - 1) << 1 | 1] + _bits_to_words(bits)


def swd_read(cycles: int) -> list[int]:
    """Header for a phase where the host releases SWDIO and samples `cycles` bits."""
    assert cycles > 0
    return [(cycles - 1) << 1]


def swd_read_words(cycles: int) -> int:
    return cycles // 32 + 1


def swd_bits(words: list[int], cycles: int) -> list[int]:
    return jtag_tdo(words, cycles)   # same packing: 32 per word, then a partial word


def swd_parity(v: int) -> int:
    return bin(v).count("1") & 1


def swd_request(apndp: int, rnw: int, addr: int) -> list[int]:
    """The 8 request bits: Start, APnDP, RnW, A[2], A[3], Parity, Stop, Park."""
    a2, a3 = (addr >> 2) & 1, (addr >> 3) & 1
    return [1, apndp, rnw, a2, a3, swd_parity(apndp | rnw << 1 | a2 << 2 | a3 << 3), 0, 1]


SWD_ACK_OK, SWD_ACK_WAIT, SWD_ACK_FAULT = 0b001, 0b010, 0b100


def swd_line_reset() -> list[int]:
    """At least 50 cycles high, then idle cycles low."""
    return [1] * 56 + [0] * 8


# ---- onewire: one word per command
ONEWIRE_RESET = 0x0000_0001


def onewire_presence(word: int) -> bool:
    """True if a device answered the reset (the line was low at the sample point)."""
    return (word >> 31) & 1 == 0


def onewire_touch(byte: int) -> int:
    """Write `byte` (touch 0xFF to read one). Bits are inverted: 1 = pull low."""
    return (~byte & 0xFF) << 1


def onewire_byte(word: int) -> int:
    """The byte seen on the line during a touch."""
    return (word >> 24) & 0xFF


def onewire_crc8(data: bytes) -> int:
    """Dallas/Maxim CRC-8 (x^8 + x^5 + x^4 + 1, reflected): 0 over data + its CRC."""
    crc = 0
    for byte in data:
        for _ in range(8):
            mix = (crc ^ byte) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            byte >>= 1
    return crc


# ---- ps2_rx: one word per frame, the 11 bits in [31:21]
def ps2_frame(word: int) -> tuple[int, bool]:
    """(data byte, frame good?): start 0, odd parity, stop 1. A 0 word is a cut-short frame."""
    f = (word >> 21) & 0x7FF
    data = (f >> 1) & 0xFF
    par = (f >> 9) & 1
    ok = word != 0 and (f & 1) == 0 and (f >> 10) & 1 == 1 and (bin(data).count("1") + par) & 1 == 1
    return data, ok


# ---- can: classic CAN 2.0A data frames, stuffed and CRC'd on the host
def can_crc15(bits: list[int]) -> int:
    """CRC-15/CAN (x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1) over unstuffed bits."""
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= 0x4599
    return crc


def can_stuff(bits: list[int]) -> list[int]:
    """Insert a complement bit after every 5 equal bits."""
    out, run, last = [], 0, None
    for b in bits:
        out.append(b)
        run = run + 1 if b == last else 1
        last = b
        if run == 5:
            out.append(1 - b)
            last, run = 1 - b, 1
    return out


def can_frame(ident: int, data: bytes) -> tuple[list[int], list[int]]:
    """(checked, unchecked) bits of a data frame. Checked: SOF to the CRC delimiter,
    stuffed; the engine stops on the first bit the bus does not echo. Unchecked:
    ACK slot, ACK delimiter, EOF (all sent recessive; the engine reads them back)."""
    assert 0 <= ident < 0x800 and len(data) <= 8
    bits = [0] + [(ident >> i) & 1 for i in range(10, -1, -1)] + [0, 0, 0]   # SOF, ID, RTR, IDE, r0
    bits += [(len(data) >> i) & 1 for i in range(3, -1, -1)]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    crc = can_crc15(bits)
    bits += [(crc >> i) & 1 for i in range(14, -1, -1)]
    return can_stuff(bits) + [1], [1] * 9


def can_words(checked: list[int], unchecked: list[int]) -> list[int]:
    """Header ((checked - 1) << 16 | (unchecked - 1)), then all bits MSB first."""
    assert 0 < len(unchecked) <= 32
    bits = checked + unchecked
    words = [(len(checked) - 1) << 16 | (len(unchecked) - 1)]
    for i in range(0, len(bits), 32):
        chunk = bits[i:i + 32]
        words.append(sum(b << (31 - j) for j, b in enumerate(chunk)))
    return words


def can_result(readback: int, status: int, checked: int, unchecked: int) -> tuple[bool, int | None]:
    """(acked, index of the first checked bit the bus did not echo, or None)."""
    if status == 0xFFFF_FFFF:
        return ((readback >> (unchecked - 1)) & 1) == 0, None
    return False, checked - 1 - status
