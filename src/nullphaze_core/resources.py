# RDS owns resource framing while the established recipes own behavior. Preserve opaque
# sections, native string ordering and layer dependency slices around the targeted edits.
# Boundary names here: add_dependencies, patch_mrea, patch_world, make_string_table,
# patch_tweaks.
"""RDS resource framing with explicit compatibility-preserving game edits."""
import construct as cs
from .scripts import Evaluator
from retro_data_structures.formats.mrea import _CATEGORY_ENCODINGS, AreaDependencies
from retro_data_structures.formats.strg import STRG_V3
from retro_data_structures.base_resource import Dependency
from .binary import FormatError, pad
from .scripts import apply_layer
from .rds_formats import GAME, MREA, MLVL, parse_exact, read_world
from typing import List, Dict, Any

# NOTE : I can't figure out what type dependencies are ; 
# Even though there is a `Dependency` class, it doesn't have the same operations used here
def add_dependencies(data : bytes, dependencies : List[Dict[str, Any]]) -> bytes :
    """Adds given dependencies to the MREA dependency section of choice"""
    # Parse the data according to the dependecy section schema in RDS
    schema = _CATEGORY_ENCODINGS['dependencies_section']
    raw = parse_exact(schema, data)

    # Append to the common tail; the existing per-layer offsets stay intact.
    raw.dependencies.extend(
        cs.Container(
            asset_id=item['file_id'],
            type=item['resource_type'].decode('ascii')
        ) 
        for item in dependencies if item['resource_type'] != b'STRM'
    )
    return schema.build(raw, target_game=GAME)


# NOTE : the `codec` argument is unused
def patch_mrea(data : bytes, identity : Any, area_index : int, plan : Dict[str, Any], codec : Any, evaluator : Evaluator) -> bytes :
    """Applies modifications to a given MREA file"""
    try:
        raw = parse_exact(MREA, data)

        # Check MREA version
        # NOTE : Suggest changing 30 to RDS's `MREAVersion.Corruption.value` for readability purposes
        if int(raw.version) != 30:
            raise FormatError('Expected Corruption MREA version 30')

        # Check if all categories listed in the MREA are supposed to be accounted for
        known_categories = set(MREA._get_categories(raw.version))
        if set(raw.header.section_index) - known_categories:
            raise FormatError('Unknown MREA section category; refusing to discard its identity')

        # Acquire required sections from the MREA, and check their presence
        layers = raw.raw_sections.get('script_layers_section')
        deps = raw.raw_sections.get('dependencies_section')
        if layers is None or deps is None:
            raise FormatError('Required MREA section index missing')

        # Apply each layer
        for index, layer in enumerate(layers):
            layers[index] = apply_layer(layer, plan, identity, area_index, evaluator)

        # Put additionnal dependencies in the MREA, if any
        additions = plan['dependency_patches'].get(str(identity), [])
        if additions:
            deps[0] = add_dependencies(deps[0], additions)

        return pad(MREA.build(raw, target_game=GAME), 64, 255)

    except (cs.ConstructError, ValueError, KeyError, IndexError, AssertionError) as error:
        raise FormatError(f'RDS could not patch MREA {identity:016X}: {error}') from error


def patch_world(data : bytes, identity : Any, operations : List[Dict[str, Any]]) -> bytes:
    """Apply modifications to an MLVL file"""
    # Parse MLVL data from bytes
    raw, envelope = read_world(data)

    for operation in operations:
        # Skip all operations irrelevant to the current MLVL
        if operation['mlvl_id'] != identity:
            continue
        
        # Get operation's area index and check if it isn't out of bounds
        index = operation['area_index']
        if not 0 <= index < len(raw.area_layer_flags):
            raise FormatError('World-layer rule targets a missing area')

        # Go through each layer to activate / deactivate
        flags = raw.area_layer_flags[index]
        for state, key in ((True, 'bits_to_activate'), (False, 'bits_to_deactivate')):
            for bit in operation[key]:
                
                # Check whether the bit is within the 64 layer limit
                if not 0 <= bit < 64:
                    raise FormatError('Layer bit exceeds 64-bit mask')

                # Set the bit to its new value
                flags.original[bit] = state
                if bit < len(flags):
                    flags[bit] = state

    return pad(MLVL.build(raw, target_game=GAME) + b'\xff' * envelope, 64, 255)


def make_string_table(strings : List[str]) -> bytes:
    """Builds an STRG given a list of strings. Only supports english language"""
    # Keep every occurrence in forward order. The native STRG loader streams
    # these records; RDS's general Strg writer deduplicates repeated strings
    # into backward offsets, which already caused a frontend crash here.

    # Strings & offsets initialization
    strings = list(strings)
    offsets, offset = [], 0

    # Compute offsets for each entry in the table
    for text in strings:
        offsets.append(offset)
        offset += 4 + len(text.encode('utf-8')) + 1

    # Initializing STRG instance
    raw = cs.Container(
        header = cs.Container(
            version='prime3', 
            language_count=1,
            string_count=len(strings)
        ),
        name_table = {}, 
        language_ids = ['ENGL'],
        language_table = [
            cs.Container(
                strings_size = sum(len(s.encode('utf-8'))+1 for s in strings),
                string_offsets = offsets)
            ],
            strings = strings
        )

    # Exporting the STRG as binary data
    built = STRG_V3.build(raw, target_game=GAME)
    logical = 32 + 4 * len(strings) + offset

    return pad(built[:logical], 64, 255)


def patch_tweaks(data : bytes, evaluator : Evaluator) -> bytes:
    """Updates the given NTWK file through the given evaluator"""
    # NOTE : Especially given the retro modding wiki has no page for MP3's NTWK format,
    # It's not very clear what this is doing... What does "resolving the tweak" mean ?

    from retro_data_structures.formats.ntwk import Ntwk
    # NTWK is a script container too. Resolve the tweak through its generated
    # property schema instead of finding a matching four-byte sequence.

    # Parse NTWK data from given bytes
    obj = Ntwk.parse(data, GAME)

    # NOTE : This seems to be a constant rule. I don't know what it does, however...
    rule = [
        {
            'property_id': bytes.fromhex('19686BF6'),
            'property_value': {
                'kind': 'BPropertyValue', 'value': bytes.fromhex('42200000')
            }
        }
    ]

    # Update script instances with the rule above
    for instance in obj.raw.script_instances:
        instance.base_property = evaluator.properties_for(instance.type, instance.base_property, rule)

    return obj.build()
