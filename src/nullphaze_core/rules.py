# This decodes the attributed declarative catalog into plans. Catalog bytes describe IDs,
# templates and dependencies; they never invoke the recovered implementation. Boundary names
# here: catalog, decode, recipe, empty_plan, instantiate.
"""Declarative rule decoding; reference data never invokes reference code."""
import copy
import json
from functools import lru_cache
from pathlib import Path
from .binary import FormatError
from typing import Any, Dict, List, Set


@lru_cache(maxsize=1)
def catalog() -> Dict[str, Any]:
    """Load rule catalog from rules.json. Keeps a cached copy after use"""
    path = Path(__file__).parent/'data/rules.json'
    data = json.loads(path.read_text(encoding='utf-8'))

    if data['schema'] != 'nullphaze-rules-1':
        raise FormatError('Unsupported rule catalog')

    return data

# I need to explicitly define this type because it's recursive
type DecodeReturn = bytes | List[DecodeReturn]
# NOTE : It shouldn't be this function's responsability to also handle lists of values. list(map(decode, l)) does that just fine
def decode(value : Dict[str, Any] | List[Dict[str, Any]]) -> DecodeReturn :
    """Decodes a value into bytes ?"""
    if isinstance(value, dict):
        if set(value) == {'$bytes'}:
            return bytes.fromhex(value['$bytes'])

        # NOTE : I don't know how this works, considering the expression {} | () yields a TypeError in the Python shell
        return {
            key: decode(item) for key, item in value.items() if key != '$type'
        } | (
            {'kind': value['$type']} if '$type' in value else {}
        )

    if isinstance(value, list):
        return [decode(item) for item in value]

    return value


def recipe(key : str) -> DecodeReturn:
    """Returns the recipe for a given key"""
    return decode(catalog()['recipes'][key])


def empty_plan():
    """Returns a plan with empty operations"""
    return {
        key: {} if key == 'dependency_patches' else [] for key in (
            'layer_toggle_patches', 
            'layer_clear_patches', 
            'object_deletion_patches',
            'object_addition_patches', 
            'object_modification_patches', 
            'connection_deletion_patches',
            'connection_addition_patches', 
            'connection_modification_patches', 
            'dependency_patches'
        )
    }

# I need to explicitly define this type because it's recursive
type InstantiateValue = int | bytes | List[InstantiateValue] | Dict[str, InstantiateValue]
# NOTE : This time handling lists is justified because mapping is more complicated from a dict
def instantiate(value : InstantiateValue, area : Any, world : Any) -> Any:
    """Substitute documented sentinel parameters in a newly cloned recipe."""
    if isinstance(value, int):
        # NOTE : The numbers. They mean something. What it it ?
        return area if value == 0xE011223344556677 else world if value == 0xD088776655443322 else value

    if isinstance(value, bytes):
        # NOTE : I'll have two n°9s, a n°9 large, a n°6 with extra dip, 
        # two n°45s, one with cheese, and a laaarge explanation for what those numbers mean
        return value.replace(
            bytes.fromhex('E011223344556677'), area.to_bytes(8, 'big')
        ).replace(
            bytes.fromhex('D088776655443322'), world.to_bytes(8, 'big')
        )

    if isinstance(value, list):
        return [instantiate(item, area, world) for item in value]

    if isinstance(value, dict):
        return {key: instantiate(item, area, world) for key, item in value.items()}

    return value


def merge(destination : Dict[str, Any], source : Dict[str, Any], unique_additions : Set[Any] | None = None) -> None:
    """Merges source plan (?) into destination plan (?). Optionally puts unique additions into a provided set"""
    for key, values in source.items():
        # Ignore kinds
        if key == 'kind':
            continue

        # Special behavior for dependency patches
        if key == 'dependency_patches':
            for identity, dependencies in values.items():
                old = destination[key].setdefault(identity, [])
                seen = {item['file_id'] for item in old}

                for item in dependencies:
                    if item['file_id'] not in seen:
                        old.append(copy.deepcopy(item))
                        seen.add(item['file_id'])
            continue

        # Add operations to the destination
        for operation in values:
            # Put unique additions into a dedicated set
            if key == 'object_addition_patches' and unique_additions is not None:
                identity = (
                    tuple(operation['mrea_ids']), 
                    tuple(operation['layer_indexes']),
                    tuple(obj['id'] for obj in operation['script_objects'])
                )

                # NOTE : If unique_additions is a set as I think, this check isn't necessary
                if identity in unique_additions:
                    continue
                unique_additions.add(identity)

            destination[key].append(copy.deepcopy(operation))
