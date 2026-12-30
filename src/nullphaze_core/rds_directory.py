# Serialize the RDS PAK directory with the actual stored extents and alignment. Aliased
# records can reuse an extent; the payload sequence still defines the output bounds.
# Boundary names here: write_records.
"""RDS PAK directory serialization for sequential and aliased payload layouts."""
from pathlib import Path
import construct as cs
from retro_data_structures.formats.pak_wii import PAKNoData
from .binary import FormatError
from .rds_formats import GAME
from typing import List, Any, Tuple, Dict, BinaryIO
from .archives import Archive, Resource


def write_records(archive : Archive, destination : Path, records : List[Tuple[Resource, int]], payloads : List[Any], clear : bool = False) -> None :
    """Write a PAK file into the filesystem"""
    records, payloads = list(records), list(payloads)
    extent = sum(resource.size for resource in payloads)

    # Build initial PAK header, but without resource data just yet
    metadata = cs.Container(
        _header = archive.metadata._header,
        table_of_contents = cs.Container(archive.metadata.table_of_contents),
        named_resources = [] if clear else list(archive.metadata.named_resources), 
        resources = []
    )

    for resource, offset in records:
        # NOTE : This disjunction of conditions is probably big enough to warrant its own auxillary function
        # Check resource validity
        if (
            len(resource.kind) != 4 or 
            resource.size % 64 or 
            offset % 64 or
            offset < 0 or 
            offset + resource.size > extent or 
            resource.compressed not in (0, 1)
        ):
            raise FormatError('Invalid output PAK resource extent or metadata')

        # Add resource metadata to header
        metadata.resources.append(cs.Container(
            compressed=resource.compressed,
            asset_type=resource.kind.decode('ascii'), 
            asset_id=resource.identity,
            size=resource.size, 
            offset=offset
        ))

    # NOTE : I get what this is doing, but that's only because I wrote the code that does it.
    # Anyone else will probably wonder why on earth are we building just to parse immediately after
    # Launch measurement calculations
    preliminary = PAKNoData.build(metadata, target_game=GAME)
    measured = PAKNoData.parse(preliminary, target_game=GAME)

    # Set table of contents offsets
    metadata.table_of_contents.STRG = measured._resources_start - measured._named_resources_start
    metadata.table_of_contents.RSHD = measured._resources_end - measured._resources_start
    metadata.table_of_contents.DATA = extent

    # Build PAK metadata
    header = PAKNoData.build(metadata, target_game=GAME)

    # The directory can point backward to an identical payload. Keep every
    # entry and its order; removing an alias changes the native area bundles.
    streams : Dict[Path, BinaryIO] = {}
    try:
        # Write PAK file to destination
        with Path(destination).open('xb') as output:
            # Write header data
            output.write(archive.header + header[64:])

            # Write individual resources
            for resource in payloads:
                # This adds new open streams to `streams`
                resource.copy_to(output, streams)
            
            # Pad file to 64 bytes
            output.write(bytes(-output.tell() % 64))
    finally:
        for stream in streams.values():
            stream.close()
