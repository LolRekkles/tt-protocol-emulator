"""Host driver for the Protocol Emulator chip (MicroPython or CPython).

The chip's host link is SPI mode 0, MSB first, SCK at most clk/8:
  ui[0] SCK, ui[1] CS_n, ui[2] MOSI, uo[7] MISO.

Use any transport with a `transfer(list_of_bytes) -> list_of_bytes` method that
runs one CS-low frame:

    link = HwSpi(machine.SPI(0, baudrate=1_000_000, polarity=0, phase=0,
                             sck=Pin(..), mosi=Pin(..), miso=Pin(..)), Pin(.., Pin.OUT))
    chip = ProtoEmu(link)
    assert chip.read(0) == 0x50450001
    chip.load(0, json.load(open("uart_tx.json")))   # from tools/pasm.py -o
    chip.start([0])
    chip.push(0, ord("A"))

On the Tiny Tapeout demo board the RP2040 drives ui_in and reads uo_out
directly, so `BitBang` takes four small functions; adapt them to your board
firmware's pin API. Not yet tested on silicon.
"""

ID = 0x50450001
SYNC = 0xA5

# global registers (page 0)
G_ID, G_SCRATCH, G_CAPS, G_CTRL, G_ACTIVE, G_EVENTS, G_PINS_IN, G_PIN_OUT, G_PIN_OE = range(9)
# engine registers (page 1 + engine)
E_STATUS, E_TXFIFO, E_RXFIFO = 0x2A, 0x2B, 0x2C
ST_TX_FULL, ST_RX_EMPTY = 1 << 3, 1 << 12


def engine_addr(e, off):
    return ((e + 1) << 8) | off


def write_frame(addr, value):
    value &= 0xFFFFFFFF
    return [(addr >> 8) & 0x7F, addr & 0xFF,
            (value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF]


def read_frame(addr):
    return [0x80 | ((addr >> 8) & 0x7F), addr & 0xFF, 0, 0, 0, 0, 0]


def parse_read(rx):
    if rx[0] != SYNC:
        raise OSError("no sync byte from chip (got 0x%02x)" % rx[0])
    return (rx[3] << 24) | (rx[4] << 16) | (rx[5] << 8) | rx[6]


class HwSpi:
    """Hardware SPI (machine.SPI in mode 0) plus a CS_n pin."""

    def __init__(self, spi, cs):
        self.spi, self.cs = spi, cs
        cs.value(1)

    def transfer(self, tx):
        buf = bytearray(tx)
        self.cs.value(0)
        try:
            self.spi.write_readinto(bytes(buf), buf)
        finally:
            self.cs.value(1)
        return list(buf)


class BitBang:
    """Software SPI from four pin functions: sck(v), cs(v), mosi(v), miso() -> 0/1."""

    def __init__(self, sck, cs, mosi, miso):
        self.sck, self.cs, self.mosi, self.miso = sck, cs, mosi, miso
        sck(0)
        cs(1)

    def transfer(self, tx):
        self.cs(0)
        rx = []
        for byte in tx:
            r = 0
            for i in range(7, -1, -1):
                self.mosi((byte >> i) & 1)
                r = (r << 1) | self.miso()   # chip changes MISO on the falling edge
                self.sck(1)
                self.sck(0)
            rx.append(r)
        self.cs(1)
        self.mosi(0)
        return rx


class ProtoEmu:
    def __init__(self, link):
        self.link = link
        self.run_mask = 0

    # --- raw registers
    def write(self, addr, value):
        rx = self.link.transfer(write_frame(addr, value))
        if rx[0] != SYNC:
            raise OSError("no sync byte from chip (got 0x%02x)" % rx[0])

    def read(self, addr):
        return parse_read(self.link.transfer(read_frame(addr)))

    def ewrite(self, e, off, value):
        self.write(engine_addr(e, off), value)

    def eread(self, e, off):
        return self.read(engine_addr(e, off))

    # --- engines
    def check(self):
        got = self.read(G_ID)
        if got != ID:
            raise OSError("unexpected chip ID 0x%08x" % got)
        return self.read(G_CAPS) & 0xF        # number of engines

    def load(self, e, image):
        """image: the dict tools/pasm.py writes with -o (uses its 'writes' list)."""
        for off, value in image["writes"]:
            self.ewrite(e, off, value)

    def start(self, engines):
        mask = 0
        for e in engines:
            mask |= 1 << e
        self.run_mask |= mask
        self.write(G_CTRL, self.run_mask | (mask << 8))   # run + restart on the same clock

    def stop(self, engines):
        for e in engines:
            self.run_mask &= ~(1 << e)
        self.write(G_CTRL, self.run_mask)

    def status(self, e):
        return self.eread(e, E_STATUS)

    def push(self, e, word, tries=100000):
        for _ in range(tries):
            if not self.status(e) & ST_TX_FULL:
                self.ewrite(e, E_TXFIFO, word)
                return
        raise OSError("engine %d TX FIFO stayed full" % e)

    def pop(self, e, tries=100000):
        for _ in range(tries):
            if not self.status(e) & ST_RX_EMPTY:
                return self.eread(e, E_RXFIFO)
        raise OSError("engine %d RX FIFO stayed empty" % e)
