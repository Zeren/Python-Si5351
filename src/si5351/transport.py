"""I2C transport abstraction for Linux SBCs (smbus2) and hardware-free testing."""

from __future__ import annotations

from collections.abc import Sequence
from types import TracebackType
from typing import Protocol, runtime_checkable

from .models import TransportError

# SMBus block write limit on Linux i2c-dev drivers
_SMBUS_MAX_BLOCK = 32


@runtime_checkable
class I2CTransport(Protocol):
    """Minimal byte/burst register transport interface."""

    def read_byte(self, register: int) -> int: ...

    def write_byte(self, register: int, value: int) -> None: ...

    def read_block(self, register: int, length: int) -> list[int]: ...

    def write_block(self, register: int, values: Sequence[int]) -> None: ...

    def close(self) -> None: ...


class SMBusTransport:
    """Linux I2C transport backed by ``smbus2.SMBus``."""

    def __init__(self, address: int, bus_num: int = 1) -> None:
        self.address = address
        self.bus_num = bus_num
        try:
            from smbus2 import SMBus  # type: ignore[import-untyped]
        except ImportError as exc:
            raise TransportError(
                "Package 'smbus2' is required for real I2C access on Linux. "
                "Install it via `uv add smbus2` or pass a custom I2CTransport."
            ) from exc
        try:
            self._bus = SMBus(bus_num)
        except OSError as exc:
            raise TransportError(
                f"Failed to open /dev/i2c-{bus_num} for address 0x{address:02X}: {exc}"
            ) from exc
        self._closed = False

    def __enter__(self) -> SMBusTransport:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self._closed:
            raise TransportError("I2C transport is closed")

    def read_byte(self, register: int) -> int:
        self._ensure_open()
        try:
            return int(self._bus.read_byte_data(self.address, register & 0xFF))
        except OSError as exc:
            raise TransportError(f"I2C read failed at reg {register}: {exc}") from exc

    def write_byte(self, register: int, value: int) -> None:
        self._ensure_open()
        try:
            self._bus.write_byte_data(self.address, register & 0xFF, value & 0xFF)
        except OSError as exc:
            raise TransportError(f"I2C write failed at reg {register}: {exc}") from exc

    def read_block(self, register: int, length: int) -> list[int]:
        self._ensure_open()
        if length < 0:
            raise ValueError("length must be non-negative")
        result: list[int] = []
        offset = 0
        try:
            while offset < length:
                chunk = min(_SMBUS_MAX_BLOCK, length - offset)
                data = self._bus.read_i2c_block_data(
                    self.address, (register + offset) & 0xFF, chunk
                )
                if len(data) != chunk:
                    raise TransportError(
                        f"I2C short read at reg {register + offset}: "
                        f"expected {chunk}, got {len(data)}"
                    )
                result.extend(int(b) for b in data)
                offset += chunk
        except OSError as exc:
            raise TransportError(f"I2C block read failed at reg {register}: {exc}") from exc
        return result

    def write_block(self, register: int, values: Sequence[int]) -> None:
        self._ensure_open()
        if not values:
            return
        buf = [int(v) & 0xFF for v in values]
        offset = 0
        try:
            while offset < len(buf):
                chunk = buf[offset : offset + _SMBUS_MAX_BLOCK]
                self._bus.write_i2c_block_data(self.address, (register + offset) & 0xFF, chunk)
                offset += len(chunk)
        except OSError as exc:
            raise TransportError(f"I2C block write failed at reg {register}: {exc}") from exc

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._bus.close()


class MemoryI2CTransport:
    """In-memory fake Si5351 register bank for unit testing and offline simulation."""

    def __init__(self, initial: dict[int, int] | None = None) -> None:
        self.registers: dict[int, int] = {i: 0 for i in range(256)}
        if initial:
            for reg, val in initial.items():
                self.registers[reg & 0xFF] = val & 0xFF
        self.writes: list[tuple[int, list[int]]] = []
        self.closed = False

    def __enter__(self) -> MemoryI2CTransport:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def _ensure_open(self) -> None:
        if self.closed:
            raise TransportError("I2C transport is closed")

    def read_byte(self, register: int) -> int:
        self._ensure_open()
        return self.registers[register & 0xFF]

    def write_byte(self, register: int, value: int) -> None:
        self._ensure_open()
        reg = register & 0xFF
        val = value & 0xFF
        self.registers[reg] = val
        self.writes.append((reg, [val]))

    def read_block(self, register: int, length: int) -> list[int]:
        self._ensure_open()
        if length < 0:
            raise ValueError("length must be non-negative")
        return [self.registers[(register + i) & 0xFF] for i in range(length)]

    def write_block(self, register: int, values: Sequence[int]) -> None:
        self._ensure_open()
        if not values:
            return
        buf = [int(v) & 0xFF for v in values]
        for i, val in enumerate(buf):
            self.registers[(register + i) & 0xFF] = val
        self.writes.append((register & 0xFF, buf))

    def close(self) -> None:
        self.closed = True
