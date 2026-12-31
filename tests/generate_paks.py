import construct as cs
from random import Random

from retro_data_structures.formats.pak_wii import PAKNoData, ConstructPakWii, PAK_WII
from retro_data_structures.formats.pak_common import PakFile, PakBody
from retro_data_structures.compression import LZOCompressedBlockCorruption
from retro_data_structures.game_check import Game

import pytest

def compress(data: bytes) -> bytes:
    """Compress data using LZO1X"""
    return LZOCompressedBlockCorruption(len(data)).build(data)

def olir_pak() -> PakBody:
    """Creates a PAK archive containing the words of OLir"""
    fortress = b"Last sentinel of the fortress temple"
    data = PakBody(
        named_resources = [

        ],
        files = [
            PakFile(
                asset_id = 1,
                asset_type = "DUMB",
                should_compress = False,
                uncompressed_data = b"Hear the words of O-Lir",
                compressed_data = None,
                extra = None
            ),
            PakFile(
                asset_id = 2,
                asset_type = "DUMB",
                should_compress = True,
                uncompressed_data = None,
                compressed_data = compress(b"Last sentinel of the fortress temple"),
                extra = None,
            ),
            PakFile(
                asset_id = 3,
                asset_type = "DUMB",
                should_compress = False,
                uncompressed_data = b"May they serve you well",
                compressed_data = None,
                extra = None,
            )
        ],
        md5_hash = b"0123456789ABCDEF"
    )
    return data
    # return PAK_WII.build(data, target_game = Game.CORRUPTION)

def duplicate_random_resources(pak : PakBody) -> PakBody:
    """Duplicate random resources within a PAK"""

    # Iterate on a copy of the resource list to avoid non-termination
    for resource in pak.files[:]:
        if Random().randint(0,1):
            # Append a random amount of copies
            for i in range(1, Random().randint(1, 10)):
                pak.files.append(resource)
    
    return pak