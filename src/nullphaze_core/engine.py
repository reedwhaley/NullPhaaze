# The engine composes a plan, transforms the allowed outputs and publishes through the
# export session. Keep generated STRG registration and dependency ordering with that same
# plan. Boundary names here: generated_strings, gather_dependencies, transform_archive,
# export.
"""New streaming patch engine: plans, resource transforms and publication."""
import json
from pathlib import Path
from .archives import Archive, Resource
from .binary import FormatError
from .planner import build_plan, planet, Options
from .rules import catalog
from .resources import make_string_table, patch_mrea, patch_world, patch_tweaks
from .scripts import Evaluator
from .session import Session, verified_inputs, checksum
from .storage import available_bytes
from .rds_registration import register_generated
from .codec import Codec
from typing import List, Any, Dict, Tuple, Set, Callable

OUTPUT_ARCHIVES = (
    'Metroid1.pak',
    'Metroid3.pak',
    'Metroid4.pak', 
    'Metroid5.pak', 
    'Metroid6.pak',
    'Metroid7.pak', 
    'Metroid8.pak', 
    'FrontEnd.pak', 
    'UniverseArea.pak', 
    'Worlds.pak'
)

DEPENDENCY_ARCHIVES = (
    'FrontEnd.pak', 
    'Metroid1.pak', 
    'Metroid3.pak', 
    'Metroid4.pak', 
    'Metroid5.pak',
    'Metroid7.pak', 
    'Metroid8.pak', 
    'Logbook.pak', 
    'MiscData.pak'
)

# NOTE : This function's name is too vague. Try "generate_hints"
def generated_strings(options : Options, placements : List[int]) -> Dict[Any, Resource]:
    """Generates hints string table resources"""
    names = catalog()['itemNames']
    locations = {}

    # Link hyper hints with their respective planet
    for name, key in [('HyperMissile', 'hyper_missile'), ('HyperGrapple', 'hyper_grapple')]:
        try:
            index = placements.index(names.index(name))
        except ValueError:
            index = -1

        locations[key] = planet(index)
    result = {}

    for definition in catalog()['strings']:
        strings = definition['language_modifications'][0]['strings']
        # Skip hyper hints if disabled
        if not options.hyper_hints and any('{hyper_' in value for value in strings):
            continue

        encoded = make_string_table([value.format(**locations) for value in strings])
        identity = definition['resource_id']
        result[identity] = Resource(identity, b'STRG', 0, len(encoded), data=encoded)

    return result


def gather_dependencies(archives : Dict[str, Archive], plan : Dict[str, Any], strings : Dict[Any, Resource]) -> Dict[Any, Resource]:
    """Go through given archives and string tables to link dependencies according to a given plan"""
    requested = {item['file_id'] for values in plan['dependency_patches'].values() for item in values}
    result = {}

    # Go through all dependencies in the game looking for requested deps
    for name in DEPENDENCY_ARCHIVES:
        # NOTE : I don't understand how seen is useful : identities should be unique, so if you add the
        # identity to result multiple times, the association should still be the same
        seen = set()
        for resource in archives[name].resources:
            # NOTE : the resource.identity not in seen check is useless : seen is a set, so elements appear at most once
            # An the assignment in result should leave it unchanged
            if resource.identity in requested and resource.identity not in seen:
                result[resource.identity] = resource
                seen.add(resource.identity)

    # Get string table resources pointed by the requested deps
    for identity in requested - result.keys():
        if identity not in strings:
            raise FormatError(f'Cannot resolve dependency {identity:016X}')

        result[identity] = strings[identity]

    return result


# NOTE : Unlike what the function's name implies, it doesn't return an archive, but a list of resources
# It should return an archive or change names
def transform_archive(
        archive : Archive, 
        plan : Dict[str, Any], 
        dependencies, strings, 
        codec : Codec, 
        evaluator : Evaluator, 
        start_index : int = 1
    ) -> List[Resource]:
    """Patches an archive's resources given a plan"""
    result = [] 
    # NOTE : Current and previous handle dependencies, their names should make that apparent
    current = set()
    # NOTE : If previous isn't going to change sizes, a tuple might be preferable
    previous : List[Set[Any]] = [set(), set(), set()]
    area_index = start_index

    for resource in archive.resources:
        # Add string table resources unconditionally
        if resource.identity in strings:
            result.append(strings[resource.identity])
            continue

        current.add(resource.identity)

        # Patch MLVL resources according to plan
        if resource.kind == b'MLVL':
            resource = resource.updated(patch_world(resource.read(), resource.identity, plan['layer_toggle_patches']))
            area_index = start_index
        # Patch MREA resources according to plan
        elif resource.kind == b'MREA':
            # Handle dependencies
            for dependency in plan['dependency_patches'].get(str(resource.identity), []):
                identity = dependency['file_id']

                if identity not in current and not any(identity in group for group in previous):
                    result.append(strings.get(identity, dependencies[identity]))
                    current.add(identity)

            # NOTE : Why not just decompress the resource ?
            if resource.compressed:
                raise FormatError('Unsupported externally compressed MREA')

            resource = resource.updated(patch_mrea(resource.read(), resource.identity, area_index, plan, codec, evaluator))

        # Add resource after patching
        result.append(resource)

        # Cycle area indices and dependency history when handling MREAs or MLVLs
        if resource.kind in (b'MREA', b'MLVL'):
            if resource.kind == b'MREA':
                area_index += 1

            previous = [current, previous[0], previous[1]]
            current = set()

    return result


# NOTE : In the future, this is the kind of function that could benefit from a mutli-threaded approach to accelerate export substantially
def export(
    source : Path, 
    output : Path, 
    options : Options, 
    progress : Callable[[str], None] = lambda message: None, 
    codec : Codec | None = None, 
    random_seed : Any = None
):
    plan, placements = build_plan(options)
    # RDS owns LZO framing now. Keep the codec argument for caller compatibility.
    evaluator = Evaluator(random_seed)

    with Session(source, output) as session:
        progress('Verifying immutable source files')
        inputs = verified_inputs(session.source)
        # NOTE : Numbers
        expected = sum(inputs[name]['size'] for name in (*OUTPUT_ARCHIVES, 'Standard.ntwk'))+256*1024**2

        if available_bytes(session.output.parent) < expected:
            # NOTE : Numbers
            raise FormatError(f'Insufficient free space: allow {expected/1024**3:.1f} GiB for patched files')

        archives = {name: Archive(session.source/name) for name in set(OUTPUT_ARCHIVES+DEPENDENCY_ARCHIVES)}
        strings = generated_strings(options, placements)
        # NOTE : (For myself this time) Typing inconsistency here : add dicts to accepted types
        manager, registration = register_generated(session.source, archives, strings)
        dependencies = gather_dependencies(archives, plan, strings)

        for name in OUTPUT_ARCHIVES:
            progress('Patching '+name)
            archive = archives[name]
            remove_space = name == 'Metroid8.pak' and not options.retain_space_assets

            # NOTE : I allowed myself to change the syntax of the expression a little bit because Python syntax is a pain to format around
            resources = []
            if name == 'Metroid8.pak' and not remove_space:
                resources = archive.resources
            else:
                resources = transform_archive(
                    archive, 
                    plan, 
                    dependencies, 
                    strings, 
                    # NOTE : The case where codec is None isn't handled
                    codec, 
                    evaluator, 
                    0 if name == 'UniverseArea.pak' else 1
                )

            archive.write(session.staging/name, resources, clear=remove_space)

        tweak = (session.source/'Standard.ntwk').read_bytes()
        (session.staging/'Standard.ntwk').write_bytes(patch_tweaks(tweak, evaluator))

        progress('Verifying source and output hashes')

        outputs = {path.name: checksum(path) for path in session.staging.iterdir()}

        # Verify checksum integrity
        for name, state in inputs.items():
            if checksum(session.source/name) != state['sha256']:
                raise FormatError('Input changed during export: '+name)

        # Verify output file amount integrity
        if len(outputs) != 11:
            raise FormatError('Expected eleven output files')

        session.commit()

    return {
        'completed': True, 
        'implementation': 'nullphaze_core_rds', 
        # NOTE : Might be better to put this as a constant somewhere else, makes it easier to bump
        'formatBackend': 'retro-data-structures==0.44.1+nullphaze.20261024', 
        'input': str(Path(source).resolve()),
        'output': str(Path(output).resolve()), 
        'inputFiles': inputs, 
        'outputs': outputs,
        'generatedAssetRegistration': registration,
        'resolvedPropertyFields': sum(evaluator.resolutions.values()),
        'absentPropertySelectors': sum(evaluator.absent.values()),
        'propertyWrites': evaluator.propertyWrites, 
        'recoveredRuntimeRequired': False,
        'gameplayVerified': False
    }
