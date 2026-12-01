from collections import OrderedDict

import pytest
from hypothesis import given
from hypothesis import strategies as st

from tilecraft.cache import ByteLRU


def test_get_returns_stored_value_and_counts_hits_and_misses() -> None:
    cache: ByteLRU[str, bytes] = ByteLRU(10)
    assert cache.get("a") is None
    assert cache.put("a", b"xyz", 3)
    assert cache.get("a") == b"xyz"
    assert cache.get("a") == b"xyz"
    assert cache.get("b") is None
    assert (cache.hits, cache.misses, cache.evictions) == (2, 2, 0)
    assert cache.size == 3
    assert len(cache) == 1


def test_evicts_least_recently_used_first() -> None:
    cache: ByteLRU[str, int] = ByteLRU(3)
    cache.put("a", 1, 1)
    cache.put("b", 2, 1)
    cache.put("c", 3, 1)
    assert cache.get("a") == 1  # "a" becomes most recently used
    cache.put("d", 4, 1)  # evicts "b", the least recently used
    assert cache.get("b") is None
    assert cache.get("a") == 1
    assert cache.get("c") == 3
    assert cache.get("d") == 4
    assert cache.evictions == 1


def test_one_large_put_evicts_as_many_entries_as_needed() -> None:
    cache: ByteLRU[str, int] = ByteLRU(10)
    for name in "abcd":
        cache.put(name, 0, 2)
    assert cache.put("big", 9, 7)
    assert cache.evictions == 3
    assert cache.get("a") is None
    assert cache.get("b") is None
    assert cache.get("c") is None
    assert cache.get("d") == 0
    assert cache.get("big") == 9
    assert cache.size == 9


def test_entry_exactly_filling_budget_is_stored() -> None:
    cache: ByteLRU[str, int] = ByteLRU(4)
    assert cache.put("a", 1, 4)
    assert cache.size == 4
    assert cache.get("a") == 1


def test_item_larger_than_budget_is_not_stored_and_evicts_nothing() -> None:
    cache: ByteLRU[str, int] = ByteLRU(5)
    cache.put("a", 1, 2)
    assert not cache.put("huge", 2, 6)
    assert cache.get("huge") is None
    assert cache.get("a") == 1
    assert cache.evictions == 0
    assert cache.size == 2


def test_oversized_put_drops_previous_value_under_same_key() -> None:
    cache: ByteLRU[str, int] = ByteLRU(5)
    cache.put("a", 1, 2)
    assert not cache.put("a", 2, 6)
    assert cache.get("a") is None
    assert cache.size == 0


def test_replacing_a_key_updates_value_and_size() -> None:
    cache: ByteLRU[str, int] = ByteLRU(10)
    cache.put("a", 1, 4)
    cache.put("a", 2, 1)
    assert cache.get("a") == 2
    assert cache.size == 1
    assert len(cache) == 1
    assert cache.evictions == 0


def test_replacing_a_key_refreshes_its_recency() -> None:
    cache: ByteLRU[str, int] = ByteLRU(2)
    cache.put("a", 1, 1)
    cache.put("b", 2, 1)
    cache.put("a", 3, 1)
    cache.put("c", 4, 1)  # "b" is now the least recently used
    assert cache.get("b") is None
    assert cache.get("a") == 3


def test_zero_budget_stores_nothing_but_zero_sized_items() -> None:
    cache: ByteLRU[str, int] = ByteLRU(0)
    assert not cache.put("a", 1, 1)
    assert cache.put("empty", 2, 0)
    assert cache.get("empty") == 2
    assert cache.get("a") is None


def test_default_budget_is_64_mib() -> None:
    assert ByteLRU[str, int]().max_bytes == 64 * 1024 * 1024


def test_negative_budget_is_rejected() -> None:
    with pytest.raises(ValueError, match="max_bytes"):
        ByteLRU[str, int](-1)


def test_negative_size_is_rejected() -> None:
    cache: ByteLRU[str, int] = ByteLRU(10)
    with pytest.raises(ValueError, match="size"):
        cache.put("a", 1, -1)
    assert len(cache) == 0


@given(
    budget=st.integers(min_value=0, max_value=40),
    ops=st.lists(
        st.tuples(
            st.sampled_from("abcdef"),
            st.one_of(st.none(), st.integers(min_value=0, max_value=50)),
        ),
        max_size=80,
    ),
)
def test_matches_reference_model(budget: int, ops: list[tuple[str, int | None]]) -> None:
    """Random get/put sequences agree with a plain OrderedDict model and respect the budget.

    A ``None`` operation is a get; an integer is a put whose value is its size.
    """
    cache: ByteLRU[str, int] = ByteLRU(budget)
    model: OrderedDict[str, int] = OrderedDict()
    evictions = 0
    hits = misses = 0
    for key, size in ops:
        if size is None:
            expected = model.get(key)
            if expected is None:
                misses += 1
            else:
                hits += 1
                model.move_to_end(key)
            assert cache.get(key) == expected
            continue
        model.pop(key, None)
        if size <= budget:
            while sum(model.values()) + size > budget:
                model.popitem(last=False)
                evictions += 1
            model[key] = size
        stored = cache.put(key, size, size)
        assert stored == (size <= budget)
        assert cache.size <= budget
        assert cache.size == sum(model.values())
    assert (cache.hits, cache.misses, cache.evictions) == (hits, misses, evictions)
