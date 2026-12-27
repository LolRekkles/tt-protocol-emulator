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


# ---- ws2812
def ws2812_word(r: int, g: int, b: int) -> int:
    return (g & 0xFF) << 24 | (r & 0xFF) << 16 | (b & 0xFF) << 8


# ---- spi_target
def spi_target_reply(byte: int) -> int:
    return (byte & 0xFF) << 24
