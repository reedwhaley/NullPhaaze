import pytest

from retro_data_structures.base_resource import Dependency, AssetId
from retro_data_structures.formats.pak_common import PakFile

from nullphaze_core.pak_compaction import compact
from generate_paks import duplicate_random_resources, olir_pak

def test_compact():
    """Test resource deduplication in PAKs"""
    pak, duped = olir_pak(), compact(duplicate_random_resources(olir_pak()))

    # Check named resources section equality
    for (pak_name, pak_dependency), (duped_name, duped_dependency) in zip(pak.named_resources, duped.named_resources):
        assert pak_name == duped_name

        match pak_dependency, duped_dependency:
            case Dependency(pak_type, pak_id), Dependency(duped_type, duped_id):
                assert pak_type == duped_type and pak_id == pak_id
            case _, _:
                assert False

    # AssetId projection
    def proj_id(asset : PakFile) -> AssetId:
        return asset.asset_id

    # Check resource table unicity
    # We manually count unique assets from the original file by building a set from its Ids
    # The deduplicated list should have no duplicates, therefore we keep it as a list
    # NOTE : Do we want to preserve order as well ?
    assert len(set(map(proj_id, pak.files))) == len(list(map(proj_id, duped.files)))