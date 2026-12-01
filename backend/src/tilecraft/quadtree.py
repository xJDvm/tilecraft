"""Point-region quadtree over axis-aligned bounding boxes.

Boxes are ``(minx, miny, maxx, maxy)`` tuples of floats. Intersection is
closed: boxes that merely touch along an edge or at a corner intersect.
Each item is stored exactly once, either in the smallest node that fully
contains its box or in the node where it first spans several children.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Generic, TypeVar

BBox = tuple[float, float, float, float]

T = TypeVar("T")


@dataclass
class _Entry(Generic[T]):
    """An inserted item together with its box and insertion sequence number."""

    seq: int
    bbox: BBox
    item: T


@dataclass
class _Node(Generic[T]):
    """A quadtree node covering ``bounds``; ``children`` is set once it splits."""

    bounds: BBox
    depth: int
    entries: list[_Entry[T]] = field(default_factory=list)
    children: list[_Node[T]] | None = None


def _check_bbox(box: BBox) -> None:
    """Raise ValueError unless ``box`` is well formed (NaN values are rejected)."""
    if not (box[0] <= box[2] and box[1] <= box[3]):
        raise ValueError(f"malformed bounding box: {box!r}")


def _contains(outer: BBox, inner: BBox) -> bool:
    """Return True if ``inner`` lies entirely within ``outer``."""
    return (
        outer[0] <= inner[0]
        and outer[1] <= inner[1]
        and inner[2] <= outer[2]
        and inner[3] <= outer[3]
    )


def _intersects(a: BBox, b: BBox) -> bool:
    """Return True if the closed boxes ``a`` and ``b`` share at least one point."""
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


class QuadTree(Generic[T]):
    """Spatial index mapping bounding boxes to items.

    A leaf that holds more than ``max_items`` entries splits into four
    quadrants, unless it already sits at ``max_depth``. Entries that fit
    entirely inside one quadrant move down into it; entries spanning several
    quadrants stay in the parent. Identical boxes therefore never cause
    unbounded recursion: depth is capped and the deepest leaf simply grows.
    """

    def __init__(
        self,
        bounds: BBox,
        max_items: int = 16,
        max_depth: int = 16,
    ) -> None:
        """Create an empty tree covering ``bounds``.

        Args:
            bounds: The region every inserted box must lie within.
            max_items: Leaf capacity before it splits (must be at least 1).
            max_depth: Deepest level a node may split into (must be at least 0).

        Raises:
            ValueError: If ``bounds`` is malformed or the limits are invalid.
        """
        _check_bbox(bounds)
        if max_items < 1:
            raise ValueError(f"max_items must be >= 1, got {max_items}")
        if max_depth < 0:
            raise ValueError(f"max_depth must be >= 0, got {max_depth}")
        self._root: _Node[T] = _Node(bounds, depth=0)
        self._max_items = max_items
        self._max_depth = max_depth
        self._count = 0

    def __len__(self) -> int:
        """Return the number of items inserted so far."""
        return self._count

    def insert(self, bbox: BBox, item: T) -> None:
        """Index ``item`` under ``bbox``.

        Raises:
            ValueError: If ``bbox`` is malformed or not contained in the tree bounds.
        """
        _check_bbox(bbox)
        if not _contains(self._root.bounds, bbox):
            raise ValueError(f"bbox {bbox!r} lies outside tree bounds {self._root.bounds!r}")
        self._place(self._root, _Entry(self._count, bbox, item))
        self._count += 1

    def query(self, rect: BBox) -> list[T]:
        """Return every item whose box intersects ``rect``.

        Results are unique and listed in insertion order.

        Raises:
            ValueError: If ``rect`` is malformed.
        """
        _check_bbox(rect)
        hits: list[_Entry[T]] = []
        stack = [self._root]
        while stack:
            node = stack.pop()
            if not _intersects(node.bounds, rect):
                continue
            hits.extend(entry for entry in node.entries if _intersects(entry.bbox, rect))
            if node.children is not None:
                stack.extend(node.children)
        hits.sort(key=lambda entry: entry.seq)
        return [entry.item for entry in hits]

    def _place(self, node: _Node[T], entry: _Entry[T]) -> None:
        """Store ``entry`` at the deepest node that fully contains its box."""
        while node.children is not None:
            child = next((c for c in node.children if _contains(c.bounds, entry.bbox)), None)
            if child is None:
                node.entries.append(entry)
                return
            node = child
        node.entries.append(entry)
        if len(node.entries) > self._max_items and node.depth < self._max_depth:
            self._split(node)

    def _split(self, node: _Node[T]) -> None:
        """Give a leaf four children and redistribute its entries."""
        minx, miny, maxx, maxy = node.bounds
        midx = (minx + maxx) / 2
        midy = (miny + maxy) / 2
        depth = node.depth + 1
        node.children = [
            _Node((minx, miny, midx, midy), depth),
            _Node((midx, miny, maxx, midy), depth),
            _Node((minx, midy, midx, maxy), depth),
            _Node((midx, midy, maxx, maxy), depth),
        ]
        pending, node.entries = node.entries, []
        for entry in pending:
            self._place(node, entry)
