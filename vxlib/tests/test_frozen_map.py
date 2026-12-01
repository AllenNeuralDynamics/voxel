import copy

from vxlib.frozen_map import FrozenMap


def test_a_frozen_map_keeps_its_own_copy() -> None:
    source = {"wheel": "gfp"}
    frozen = FrozenMap(source)
    source["wheel"] = "rfp"

    assert frozen["wheel"] == "gfp"


def test_equal_frozen_maps_hash_the_same_and_differ_from_a_dict() -> None:
    first, second = FrozenMap({"a": 1, "b": 2}), FrozenMap([("b", 2), ("a", 1)])

    assert first == second
    assert hash(first) == hash(second)
    assert first != {"a": 1, "b": 2}


def test_a_frozen_map_survives_a_deepcopy() -> None:
    frozen = FrozenMap({"a": 1})

    assert copy.deepcopy(frozen) == frozen
