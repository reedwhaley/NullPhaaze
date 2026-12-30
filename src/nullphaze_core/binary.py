# These primitives bound each read and offset before the resource adapters use it. A short
# read is a format error rather than an implicit zero-filled field. Boundary names here:
# FormatError, pad, pack, Reader.
"""Bounded binary primitives. All offsets and counts are checked before use."""
import struct
from typing import List, Any
from typing_extensions import Buffer


class FormatError(ValueError):
    pass


def pad(data : bytes, alignment : int, fill : int = 0) -> bytes :
    """Pads data to a given alignment with the given value"""
    # NOTE : Make sure fill is between 0x00 and 0xFF, otherwise unexpected padding length will ensue
    return bytes(data)+bytes([fill])*((-len(data)) % alignment)


# NOTE : A similar function exists in rule_values, but without the error handling conversion
def pack(fmt : str, *values : Any) -> bytes:
    """A shortcut to struct's pack implementation, converting its errors into FormatErrors"""
    try:
        return struct.pack('>'+fmt, *values)
    except struct.error as error:
        raise FormatError(str(error)) from error


class Reader:
    """Handles reading a stream of bytes for parsing purposes"""
    def __init__(self, data : Buffer) -> None:
        self.data = memoryview(data)
        self.pos = 0

    @property
    def remaining(self) -> int:
        """Returns how many bytes are left to read"""
        return len(self.data)-self.pos

    def read(self, count : int) -> bytes:
        """Read exactly the given amount of bytes. Raises an error if attempting to read beyond boundaries"""
        # NOTE : You are comparing an integer to a method
        # Check read count soundness
        if count < 0 or count > self.remaining:
            raise FormatError(f'Truncated record at {self.pos}: need {count}, have {self.remaining}')

        result = self.data[self.pos:self.pos+count].tobytes()
        self.pos += count
        return result

    # NOTE : I have to put the Any return type as there is no enforcement in place for the type of the returned value
    def number(self, fmt : str) -> Any:
        """Read a number given its format"""
        return struct.unpack('>'+fmt, self.read(struct.calcsize('>'+fmt)))[0]

    def u8(self) -> Any: 
        """Reads an unsigned byte""" 
        return self.number('B')
    def u16(self) -> Any: 
        """Reads an unsigned short"""
        return self.number('H')
    def u32(self) -> Any: 
        """Reads an unsigned int"""
        return self.number('I')
    def u64(self) -> Any: 
        """Reads an unsigned long"""
        return self.number('Q')

    # NOTE : I assume this is used for length prefixed arrays. In that case, why not just read the whole array ?
    # Reading just the length leads to a counterintuitive semantic where a method that aims to check a property
    # Also advances the stream pointer
    def count(self, stride : int, width : int = 4) -> int:
        """Reads a number of given widths 2 or 4, then checks if the size is coherent with remaining bytes length"""
        count = self.number({2: 'H', 4: 'I'}[width])

        if count > self.remaining//stride:
            raise FormatError(f'Count {count} exceeds bounded record')

        return count

    # NOTE : The method name is slightly misleading, as it doesn't imply a return value.
    # Perhaps "read_to_alignment" works
    def align(self, alignment : int) -> bytes:
        """Reads enough bytes to reach the desired alignments"""
        return self.read((-self.pos) % alignment)

    def cstring(self) -> str:
        """Read a null-terminated string"""
        start = self.pos

        # NOTE : Again, you're not calling the method here, I don't know how this function works then
        while self.remaining:
            if self.u8() == 0:
                return self.data[start:self.pos-1].tobytes().decode('utf-8')

        raise FormatError('Unterminated string')
