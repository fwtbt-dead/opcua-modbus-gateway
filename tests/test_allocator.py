from opcmodbus.mapping.allocator import (
    auto_allocate,
    find_free_slot,
    mapping_count,
    validate_mappings,
)
from opcmodbus.mapping.model import Area, DataType, OnError, TagMapping, WordOrder


def tag(name="t", dtype=DataType.float, area=Area.holding, address=None, length=1, enabled=True, **kw):
    return TagMapping(
        node_id=f"ns=2;s={name}", name=name, datatype=dtype, area=area, address=address,
        length=length, enabled=enabled, **kw,
    )


class TestFindFreeSlot:
    def test_empty(self):
        assert find_free_slot([], 2, 100) == 0

    def test_skip_occupied(self):
        assert find_free_slot([(0, 2)], 2, 100) == 2
        assert find_free_slot([(0, 4), (4, 6)], 2, 100) == 6

    def test_fill_gap(self):
        assert find_free_slot([(0, 2), (6, 10)], 2, 100) == 2
        assert find_free_slot([(0, 2), (6, 10)], 5, 100) == 10

    def test_alignment(self):
        # дырка [1..4), но нужно 2 регистра с выравниванием 4 → 4 (после 4 свободно)
        assert find_free_slot([(0, 1)], 2, 100, alignment=4) == 4
        assert find_free_slot([(0, 2), (2, 3)], 2, 100, alignment=2) == 4

    def test_alignment_skips_small_gap(self):
        assert find_free_slot([(0, 2), (4, 10)], 2, 100, alignment=4) == 12

    def test_no_space(self):
        assert find_free_slot([(0, 99)], 2, 100) is None
        assert find_free_slot([], 4, 3) is None
        assert find_free_slot([(0, 98)], 2, 100) == 98  # ровно помещается в хвост

    def test_exact_fit(self):
        assert find_free_slot([(0, 8)], 2, 10) == 8

    def test_start_offset(self):
        assert find_free_slot([], 2, 100, start=10) == 10
        assert find_free_slot([(10, 12)], 2, 100, start=10) == 12


class TestAutoAllocate:
    def test_sequential_with_alignment(self):
        tags = [
            tag("f1", DataType.float),      # 0..1
            tag("i1", DataType.int16),      # 2
            tag("d1", DataType.double),     # выравнивание 4 → 4..7
            tag("f2", DataType.float),      # 8..9
            tag("s1", DataType.string, length=5),  # 10..14
        ]
        res = auto_allocate(tags, 100, 100, align=True)
        assert [m.address for m in res] == [0, 2, 4, 8, 10]
        assert all(m.address is not None for m in res)

    def test_no_alignment_packs_densely(self):
        tags = [tag("i1", DataType.int16), tag("f1", DataType.float), tag("d1", DataType.double)]
        res = auto_allocate(tags, 100, 100, align=False)
        assert [m.address for m in res] == [0, 1, 3]

    def test_keeps_existing_addresses(self):
        tags = [tag("a", address=10), tag("b"), tag("c", address=0)]
        res = auto_allocate(tags, 100, 100)
        assert res[0].address == 10
        assert res[2].address == 0
        assert res[1].address == 2

    def test_ignores_disabled(self):
        tags = [tag("a", enabled=False), tag("b")]
        res = auto_allocate(tags, 100, 100)
        assert res[0].address is None
        assert res[1].address == 0

    def test_separate_areas(self):
        tags = [tag("h", area=Area.holding), tag("i", area=Area.input)]
        res = auto_allocate(tags, 10, 5)
        assert res[0].address == 0 and res[1].address == 0

    def test_repack_reassigns(self):
        tags = [tag("a", address=50), tag("b", address=5), tag("c")]
        res = auto_allocate(tags, 100, 100, repack=True)
        assert [m.address for m in res] == [0, 2, 4]

    def test_no_space_leaves_none(self):
        tags = [tag("a", DataType.double), tag("b", DataType.double), tag("c", DataType.double)]
        res = auto_allocate(tags, 10, 10, align=True)
        # 8 + 4 > 10 → третьему тегу места нет
        assert [m.address for m in res] == [0, 4, None]

    def test_tail_gap_not_large_enough(self):
        # свободен только хвост [8..10) — double туда не влезает
        tags = [tag("a", DataType.double), tag("b", DataType.double), tag("c", DataType.double)]
        res = auto_allocate(tags, 12, 10, align=True)
        assert [m.address for m in res] == [0, 4, 8]
        tags2 = [tag("x", address=0, dtype=DataType.double), tag("i", address=4, dtype=DataType.int16), tag("c", DataType.double)]
        res2 = auto_allocate(tags2, 12, 10, align=True)
        assert res2[2].address == 8

    def test_out_of_range_existing_ignored_for_occupancy(self):
        tags = [tag("a", address=99), tag("b", address=0)]
        res = auto_allocate(tags, 100, 100)
        assert res[0].address == 99

    def test_input_does_not_collide_with_holding(self):
        tags = [tag("h", area=Area.holding, address=0), tag("i", area=Area.input)]
        res = auto_allocate(tags, 100, 100)
        assert res[1].address == 0

    def test_original_list_unchanged(self):
        tags = [tag("a")]
        auto_allocate(tags, 100, 100)
        assert tags[0].address is None


class TestValidate:
    def test_clean_map(self):
        tags = [tag("a", address=0), tag("b", dtype=DataType.int16, address=2)]
        assert validate_mappings(tags, 100, 100) == []

    def test_unallocated_warning(self):
        issues = validate_mappings([tag("a")], 100, 100)
        assert len(issues) == 1
        assert issues[0].level == "warning"
        assert issues[0].field == "address"

    def test_out_of_range(self):
        issues = validate_mappings([tag("a", dtype=DataType.double, address=98)], 100, 100)
        assert any(i.level == "error" and "границу" in i.message for i in issues)

    def test_overlap_both_flagged(self):
        a = tag("a", address=10)
        b = tag("b", dtype=DataType.int16, address=11)
        issues = validate_mappings([a, b], 100, 100)
        errors = [i for i in issues if i.level == "error"]
        assert {i.mapping_id for i in errors} == {a.id, b.id}

    def test_adjacent_not_overlap(self):
        tags = [tag("a", address=0), tag("b", address=2)]
        assert validate_mappings(tags, 100, 100) == []

    def test_different_areas_no_overlap(self):
        tags = [tag("a", area=Area.holding, address=0), tag("b", area=Area.input, address=0)]
        assert validate_mappings(tags, 100, 100) == []

    def test_disabled_ignored(self):
        tags = [tag("a", address=0, enabled=False), tag("b", address=0)]
        assert validate_mappings(tags, 100, 100) == []

    def test_mapping_count(self):
        assert mapping_count(tag("x", DataType.bool)) == 1
        assert mapping_count(tag("x", DataType.float)) == 2
        assert mapping_count(tag("x", DataType.double)) == 4
        assert mapping_count(tag("x", DataType.string, length=7)) == 7
