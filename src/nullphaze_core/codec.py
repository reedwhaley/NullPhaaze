# This is the historical ctypes codec adapter retained as source compatibility. Active RDS
# exports use the dependency's compression path; this bundle ships no standalone codec DLL.
# Boundary names here: Codec.
"""Native MIT lzokay bridge with bounded LZO chunk envelopes."""
import ctypes
import os
import sys
from pathlib import Path
from .binary import Reader, FormatError, pack


class Codec:
    """Responsible for calling LZO1X libraries for (de)compression of raw bytes"""
    def __init__(self, path : Path | None = None) -> None:
        filename = {'darwin': 'liblzokay.dylib', 'linux': 'liblzokay.so'}.get(sys.platform, 'lzokay.dll')
        default = Path(__file__).parent/'native'/filename

        if not default.is_file():
            default = Path(__file__).resolve().parents[2]/'artifacts/core-native/Release'/filename

        # NOTE : Doesn't account for the case where both are None
        path = Path(path or os.environ.get('NULLPHAZE_CORE_CODEC', default)).resolve()
        # NOTE : Those attributes should probably be private. You don't want people interacting with those
        self.path = path
        self.library = ctypes.CDLL(str(path))

        for name in ('compress_without_dict', 'decompress'):
            function = getattr(self.library, name)
            function.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_int,
                                 ctypes.POINTER(ctypes.c_int)]
            function.restype = ctypes.c_int

    def _call(self, name : str, data : bytes, capacity : int) -> bytes:
        """Handles soundness and Python to C type conversions before calling the lzokay """
        # Check data and buffer capacity coherence
        # NOTE : What does the upper bound mean ?
        if not data or not 0 < capacity <= 256*1024**2:
            raise FormatError('Invalid codec buffer size')

        # Prepare C arguments
        source = ctypes.create_string_buffer(data)
        destination = ctypes.create_string_buffer(capacity)
        written = ctypes.c_int()

        # Call lzokay function and retain exit status
        status = getattr(self.library, name)(source, len(data), destination, capacity, ctypes.byref(written))

        # Raise error if abnormal exit or written bytes amount is out of bounds
        if status != 0 or not 0 <= written.value <= capacity:
            raise FormatError(f'LZO {name} failed: {status}')

        return destination.raw[:written.value]

    def compress(self, data : bytes) -> bytes:
        """Compress raw bytes into LZO1X"""
        # NOTE : What do the numbers mean ?
        return self._call('compress_without_dict', data, len(data)+len(data)//16+128)

    def decode_chunks(self, encoded : bytes, expected : int) -> bytes:
        """"Decompress a sequence of LZO chunks to the expected length"""
        # NOTE : The numbers
        if not 0 <= expected <= 256*1024**2:
            raise FormatError('Decoded block exceeds limit')

        reader = Reader(encoded)
        result = bytearray()

        # NOTE : Not calling the method here either. I don't even know how or why python accepts this
        # Iterating over segments
        while reader.remaining:
            # NOTE : Why not use one of the u* methods to be more explicit ?
            length = reader.number('h')
            if not length:
                raise FormatError('Zero-length LZO chunk')

            # Grab and decompress next segment
            payload = reader.read(abs(length))
            # NOTE : Numbers
            block = self._call('decompress', payload, 16384) if length > 0 else payload

            # Check whether decompressed block remains inbounds
            if len(block) > 16384 or len(result)+len(block) > expected:
                raise FormatError('LZO chunk exceeds declared output')

            result.extend(block)

        # Check final length expectations
        if len(result) != expected:
            raise FormatError('Decoded block length mismatch')

        return bytes(result)

    def encode_chunks(self, data : bytes) -> bytes:
        """Compresses data into one or more LZO chunks"""
        result = bytearray()

        # NOTE : Numbers
        # Organize chunks sequentially with respect to the data
        for offset in range(0, len(data), 16384):
            # NOTE : I have a hunch this number is the max size of an LZO chunk
            # However, this is applied to UNCOMPRESSED data, whose size after compression is completely unknown beforehand
            chunk = data[offset:offset+16384]
            encoded = self.compress(chunk)

            # Communicated length depends on the encoded chunk length
            # Compression reduces length
            if len(encoded) < len(chunk):
                result.extend(pack('h', len(encoded))+encoded)
            # Compression does not reduce length
            else:
                result.extend(pack('h', -len(chunk))+chunk)

        return bytes(result)
