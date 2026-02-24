"""Path utilities - BFS shortest path finding on the UI graph."""

from collections import deque
from typing import Optional

from graph.models import Edge
from graph.ui_graph import UIGraph


async def find_path(
    graph: UIGraph,
    from_screen: str,
    to_screen: str,
    min_confidence: float = 0.5,
) -> Optional[list[Edge]]:
    """Find shortest path between two screens using BFS.

    Only traverses edges with confidence >= min_confidence.

    Returns:
        List of Edge objects forming the path, or None if no path exists.
    """
    if from_screen == to_screen:
        return []

    # BFS
    queue: deque[tuple[str, list[Edge]]] = deque()
    queue.append((from_screen, []))
    visited: set[str] = {from_screen}

    while queue:
        current, path = queue.popleft()
        edges = await graph.get_edges_from(current)

        for edge in edges:
            if edge.confidence < min_confidence:
                continue
            if edge.to_screen in visited:
                continue

            new_path = path + [edge]
            if edge.to_screen == to_screen:
                return new_path

            visited.add(edge.to_screen)
            queue.append((edge.to_screen, new_path))

    return None
