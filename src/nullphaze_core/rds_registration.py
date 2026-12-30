# Generated strings receive explicit IDs and destination PAK membership. Register only the
# declared resources; a broad asset scan must not invent a dependency or duplicate
# registration. Boundary names here: AllowlistedProvider, register_generated.
"""Explicit registration of generated STRGs with the RDS asset manager."""

from pathlib import Path
from retro_data_structures.asset_manager import AssetManager
from retro_data_structures.file_provider import PathFileProvider
from retro_data_structures.game_check import Game
from retro_data_structures.base_resource import RawResource, AssetId
from .archives import Archive, Resource
from typing import Iterator, List, Any, Dict, Tuple


# NOTE : What does "Allowlisted" mean ? What is an "Allowlist" ?
class AllowlistedProvider(PathFileProvider):
    def __init__(self, source : Path, archives : List[Archive]) -> None :
        super().__init__(Path(source).parent)
        self.archives = tuple(archives)

    # NOTE : I don't understand how this relates to PathFileProvider's rglob implementation,
    # Or even how it relates to Pathlib's function either. Why do we need a pattern only to 
    # iterate over already collected archives instead of recursively in a file arborescence ?
    # NOTE : Inheritance imposes a compatible return type with PathFileProvider, thus Iterator[str], 
    # which is incompatible with Iterator[Archive]
    def rglob(self, pattern : str) -> Any:
        """Iterates over the provider's archives"""
        if pattern == "*.pak":
            yield from self.archives
        else:
            raise ValueError("Only allowlisted PAK enumeration is supported")

# NOTE : The argument name `strings` is a little misleading when compared to its type ; maybe `string_tables` could work ?
# NOTE : Given the function specializes in STRG resources, maybe appending `_string_tables` could make for a better name ?
def register_generated(source : Path, archives : Any, strings : Dict[AssetId, Resource]) -> Tuple[AssetManager, List[Dict[str, Any]]]:
    manager = AssetManager(AllowlistedProvider(source, archives), Game.CORRUPTION)
    receipt = []

    for identity, resource in strings.items():
        name = f"nullphaze/generated/{identity:016X}.STRG"

        # Depending on whether the resource exists
        if manager.does_asset_exists(identity):
            # Check if resource type is STRG
            if manager.get_asset_type(identity) != "STRG":
                raise ValueError("Generated string collides with non-STRG asset")

            # Replace the STRG resource with the new content
            actual = manager.replace_asset(
                identity, RawResource("STRG", resource.read())
            )
            mode = "replace"
        else:
            # Register a new STRG resource
            manager.register_custom_asset_name(name, identity)
            actual = manager.add_new_asset(name, RawResource("STRG", resource.read()))
            mode = "new"

        # Check whether Ids still match
        if actual != identity:
            raise AssertionError("Generated ID changed")

        # Fecth dependencies
        dependencies = tuple(
            manager.get_dependencies_for_asset(identity, must_exist=True)
        )

        # Add new operation to the list
        # NOTE : This looks like something that should be its own class rather than a Dict
        receipt.append(
            {
                "mode": mode,
                "id": f"{identity:016X}",
                "type": manager.get_asset_type(identity),
                "dependencies": [
                    {"id": f"{d.id:016X}", "type": d.type} for d in dependencies
                ],
            }
        )

    return manager, receipt
