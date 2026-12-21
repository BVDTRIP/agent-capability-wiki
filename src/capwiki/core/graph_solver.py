"""Typed capability graph solver with bi-temporal edges and Personalized PageRank.

Stdlib-only module providing:
  - Bi-temporal typed edges (`GraphEdge` with `requires`, `complements`,
    `alternatives`, `conflicts_with`)
  - Anti-hub Personalized PageRank (`personalized_pagerank`) with dangling-node
    redistribution back to seeds
  - Deterministic capability plan resolution (`resolve_capability_plan`):
    fallback substitution for unavailable nodes, transitive `requires` expansion,
    Kahn topological ordering, cycle detection, symmetric `uv`-style conflict
    diagnostics, and ranked related neighbor suggestions.
"""
from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence, Set as AbstractSet
from dataclasses import dataclass
from datetime import datetime, timezone
import heapq
from typing import Any, Literal

RelationType = Literal["requires", "complements", "alternatives", "conflicts_with"]

_ACTIVE_RELATIONS: frozenset[str] = frozenset({
    "requires",
    "complements",
    "alternatives",
    "conflicts_with",
})


def _parse_iso_instant(value: str, *, is_end: bool) -> datetime:
    """Parse an ISO-8601 date or datetime string to a UTC-aware datetime.

    Date-only strings (`YYYY-MM-DD`) span the full calendar day inclusively:
    start of day (`00:00:00`) for lower bounds / `as_of`, and end of day
    (`23:59:59.999999`) for `valid_until`.
    """
    text = value.strip()
    is_date_only = "T" not in text and "t" not in text and " " not in text and len(text) == 10
    parsed = datetime.fromisoformat(text)
    if is_date_only and is_end:
        parsed = parsed.replace(hour=23, minute=59, second=59, microsecond=999999)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class GraphEdge:
    """Directed, weighted, bi-temporal typed edge between two capability IDs."""

    source: str
    target: str
    relation: RelationType
    weight: float = 1.0
    provenance: str = ""
    valid_from: str | None = None
    valid_until: str | None = None

    def is_active(self, as_of: str | None = None) -> bool:
        """Return True if this edge is valid at `as_of` (inclusive bounds).

        If `as_of` is None, validity bounds are not enforced. `None` bounds
        are treated as unbounded.
        """
        if as_of is None:
            return True
        point = _parse_iso_instant(as_of, is_end=False)
        if self.valid_from is not None and point < _parse_iso_instant(self.valid_from, is_end=False):
            return False
        if self.valid_until is not None and point > _parse_iso_instant(self.valid_until, is_end=True):
            return False
        return True


@dataclass(frozen=True)
class PlanResolution:
    """Deterministic result of resolving a capability plan over a typed graph."""

    ordered_ids: tuple[str, ...]
    conflicts: tuple[dict[str, str], ...]
    fallbacks: dict[str, str]
    cycles: tuple[tuple[str, ...], ...]
    ranked_related: tuple[dict[str, Any], ...]


def personalized_pagerank(
    nodes: Sequence[str],
    edges: Sequence[GraphEdge],
    seeds: Sequence[str],
    *,
    damping: float = 0.85,
    iterations: int = 25,
    as_of: str | None = None,
) -> dict[str, float]:
    """Compute anti-hub Personalized PageRank over active non-conflict edges.

    Each outgoing edge transition probability is normalized by its source node's
    total outgoing positive weight (so high-degree hubs dilute mass per neighbor).
    Dangling nodes redistribute all of their mass back to the seed distribution.
    """
    if not (0.0 <= damping <= 1.0):
        raise ValueError(f"damping must be within [0.0, 1.0], got {damping!r}")

    node_list = list(dict.fromkeys(nodes))
    if not node_list:
        return {}
    node_set = set(node_list)

    valid_seeds = [s for s in dict.fromkeys(seeds) if s in node_set]
    if not valid_seeds:
        return {node: 0.0 for node in node_list}

    seed_weight = 1.0 / len(valid_seeds)
    teleport: dict[str, float] = {node: 0.0 for node in node_list}
    for seed in valid_seeds:
        teleport[seed] = seed_weight

    if iterations <= 0:
        return dict(teleport)

    outgoing: dict[str, dict[str, float]] = {node: {} for node in node_list}
    out_weight: dict[str, float] = {node: 0.0 for node in node_list}
    for edge in edges:
        if edge.relation == "conflicts_with" or edge.relation not in _ACTIVE_RELATIONS:
            continue
        if not edge.is_active(as_of):
            continue
        if edge.weight <= 0.0:
            continue
        if edge.source not in node_set or edge.target not in node_set:
            continue
        adj = outgoing[edge.source]
        adj[edge.target] = adj.get(edge.target, 0.0) + edge.weight
        out_weight[edge.source] += edge.weight

    scores = dict(teleport)
    base_factor = 1.0 - damping

    for _ in range(iterations):
        dangling_mass = sum(scores[u] for u in node_list if out_weight[u] == 0.0)
        reset_mass = base_factor + damping * dangling_mass
        new_scores = {u: reset_mass * teleport[u] for u in node_list}

        for u in node_list:
            total_out = out_weight[u]
            if total_out <= 0.0:
                continue
            scale = damping * scores[u] / total_out
            for v, w in outgoing[u].items():
                new_scores[v] += scale * w

        scores = new_scores

    return scores


def _find_fallback(
    node: str,
    alt_edges: Mapping[str, list[tuple[float, str]]],
    unavailable: AbstractSet[str],
) -> str | None:
    """Find the best active available alternative for an unavailable node."""
    visited: set[str] = {node}
    frontier: list[tuple[float, str]] = sorted(
        alt_edges.get(node, ()),
        key=lambda item: (-item[0], item[1]),
    )
    while frontier:
        next_level: list[tuple[float, str]] = []
        for _, candidate in frontier:
            if candidate in visited:
                continue
            visited.add(candidate)
            if candidate not in unavailable:
                return candidate
            next_level.extend(alt_edges.get(candidate, ()))
        next_level.sort(key=lambda item: (-item[0], item[1]))
        frontier = next_level
    return None


def _extract_cycles(
    nodes: AbstractSet[str],
    deps_by_node: Mapping[str, AbstractSet[str]],
) -> tuple[tuple[str, ...], ...]:
    """Deterministically extract representative cycles from remaining nodes using Tarjan SCC."""
    index_counter = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    sccs: list[list[str]] = []

    def strongconnect(v: str) -> None:
        nonlocal index_counter
        indices[v] = index_counter
        lowlinks[v] = index_counter
        index_counter += 1
        stack.append(v)
        on_stack.add(v)

        for w in sorted(deps_by_node.get(v, ())):
            if w not in nodes:
                continue
            if w not in indices:
                strongconnect(w)
                if lowlinks[w] < lowlinks[v]:
                    lowlinks[v] = lowlinks[w]
            elif w in on_stack:
                if indices[w] < lowlinks[v]:
                    lowlinks[v] = indices[w]

        if lowlinks[v] == indices[v]:
            component: list[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                component.append(w)
                if w == v:
                    break
            sccs.append(sorted(component))

    for node in sorted(nodes):
        if node not in indices:
            strongconnect(node)

    cycles: list[tuple[str, ...]] = []
    for scc in sorted(sccs):
        if len(scc) == 1:
            only = scc[0]
            if only in deps_by_node.get(only, ()):
                cycles.append((only, only))
            continue

        scc_set = set(scc)
        start = scc[0]
        # BFS for shortest deterministic cycle back to `start` inside this SCC.
        queue: deque[tuple[str, tuple[str, ...]]] = deque([(start, (start,))])
        seen: set[str] = set()
        found_cycle: tuple[str, ...] | None = None
        while queue and found_cycle is None:
            curr, path = queue.popleft()
            for nxt in sorted(deps_by_node.get(curr, ())):
                if nxt not in scc_set:
                    continue
                if nxt == start:
                    found_cycle = path + (start,)
                    break
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append((nxt, path + (nxt,)))
        if found_cycle is not None:
            cycles.append(found_cycle)

    return tuple(sorted(cycles))


def resolve_capability_plan(
    seed_ids: Sequence[str],
    edges: Sequence[GraphEdge],
    *,
    unavailable: AbstractSet[str] = frozenset(),
    max_related: int = 5,
    as_of: str | None = None,
) -> PlanResolution:
    """Resolve seeds into an ordered, conflict-checked capability plan.

    Edge semantics:
      - `requires`: `source` depends on `target` (`target` runs before `source`)
      - `alternatives`: `source` can fall back to `target` when unavailable
      - `conflicts_with`: symmetric incompatibility between `source` and `target`
      - `complements`: non-blocking affinity used by Personalized PageRank
    """
    active_edges = [
        edge
        for edge in edges
        if edge.relation in _ACTIVE_RELATIONS and edge.is_active(as_of)
    ]

    raw_seeds = list(dict.fromkeys(seed_ids))
    unavailable_set = set(unavailable)

    # Index active edges by relation.
    alt_edges: dict[str, list[tuple[float, str]]] = {}
    requires_edges: dict[str, list[str]] = {}
    conflict_edges: list[GraphEdge] = []
    node_relations: dict[str, set[str]] = {}
    graph_nodes: set[str] = set(raw_seeds)

    for edge in active_edges:
        graph_nodes.add(edge.source)
        graph_nodes.add(edge.target)
        node_relations.setdefault(edge.source, set()).add(edge.relation)
        node_relations.setdefault(edge.target, set()).add(edge.relation)

        if edge.relation == "alternatives" and edge.weight > 0.0:
            alt_edges.setdefault(edge.source, []).append((edge.weight, edge.target))
        elif edge.relation == "requires":
            requires_edges.setdefault(edge.source, []).append(edge.target)
        elif edge.relation == "conflicts_with":
            conflict_edges.append(edge)

    # Resolve unavailable seeds via alternatives.
    fallbacks: dict[str, str] = {}
    active_seeds: list[str] = []
    for seed in raw_seeds:
        if seed in unavailable_set:
            replacement = _find_fallback(seed, alt_edges, unavailable_set)
            if replacement is not None:
                fallbacks[seed] = replacement
                if replacement not in active_seeds:
                    active_seeds.append(replacement)
        else:
            if seed not in active_seeds:
                active_seeds.append(seed)

    # Expand transitive `requires` dependencies (substituting unavailable deps).
    plan_nodes: set[str] = set(active_seeds)
    deps_by_node: dict[str, set[str]] = {}
    dependents_by_node: dict[str, set[str]] = {}
    frontier: deque[str] = deque(active_seeds)

    while frontier:
        node = frontier.popleft()
        deps_by_node.setdefault(node, set())
        for raw_dep in sorted(set(requires_edges.get(node, ()))):
            resolved_dep = raw_dep
            if raw_dep in unavailable_set:
                if raw_dep in fallbacks:
                    resolved_dep = fallbacks[raw_dep]
                else:
                    replacement = _find_fallback(raw_dep, alt_edges, unavailable_set)
                    if replacement is not None:
                        fallbacks[raw_dep] = replacement
                        resolved_dep = replacement
            if resolved_dep == raw_dep and raw_dep in unavailable_set:
                # No active fallback available; keep unresolvable dep out of active plan.
                continue

            deps_by_node[node].add(resolved_dep)
            dependents_by_node.setdefault(resolved_dep, set()).add(node)
            if resolved_dep not in plan_nodes:
                plan_nodes.add(resolved_dep)
                frontier.append(resolved_dep)

    # Kahn's topological sort (prereq -> dependent) with deterministic tie-breaking.
    indegree: dict[str, int] = {
        node: len(deps_by_node.get(node, ()))
        for node in plan_nodes
    }
    ready_heap: list[str] = sorted(node for node, deg in indegree.items() if deg == 0)
    heapq.heapify(ready_heap)
    ordered: list[str] = []

    while ready_heap:
        current = heapq.heappop(ready_heap)
        ordered.append(current)
        for dependent in sorted(dependents_by_node.get(current, ())):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready_heap, dependent)

    remaining = plan_nodes - set(ordered)
    cycles = _extract_cycles(remaining, deps_by_node) if remaining else ()

    # Symmetric conflict detection among active plan nodes + external conflict exclusion set.
    seen_conflict_pairs: set[tuple[str, str]] = set()
    conflicts: list[dict[str, str]] = []
    conflicting_nodes: set[str] = set()

    for edge in sorted(
        conflict_edges,
        key=lambda e: (min(e.source, e.target), max(e.source, e.target), e.provenance),
    ):
        a, b = (edge.source, edge.target) if edge.source <= edge.target else (edge.target, edge.source)
        a_in = a in plan_nodes
        b_in = b in plan_nodes
        if a_in and b_in:
            conflicting_nodes.add(a)
            conflicting_nodes.add(b)
            if (a, b) not in seen_conflict_pairs:
                seen_conflict_pairs.add((a, b))
                reason = (
                    f"Incompatible capabilities: '{a}' conflicts with '{b}' "
                    "(both required in active plan)"
                )
                conflicts.append({
                    "a": a,
                    "b": b,
                    "reason": reason,
                    "provenance": edge.provenance,
                })
        elif a_in:
            conflicting_nodes.add(b)
        elif b_in:
            conflicting_nodes.add(a)

    # Anti-hub Personalized PageRank for related neighbor suggestions.
    ranked_related: tuple[dict[str, Any], ...] = ()
    if max_related > 0 and active_seeds:
        ppr_nodes = sorted(graph_nodes | plan_nodes)
        scores = personalized_pagerank(
            ppr_nodes,
            active_edges,
            active_seeds,
            as_of=as_of,
        )
        excluded = set(raw_seeds) | set(active_seeds) | unavailable_set | conflicting_nodes
        candidates = [
            (score, node_id)
            for node_id, score in scores.items()
            if node_id not in excluded and score > 0.0
        ]
        candidates.sort(key=lambda item: (-item[0], item[1]))
        ranked_related = tuple(
            {
                "id": node_id,
                "score": score,
                "relations": sorted(node_relations.get(node_id, ())),
            }
            for score, node_id in candidates[:max_related]
        )

    return PlanResolution(
        ordered_ids=tuple(ordered),
        conflicts=tuple(conflicts),
        fallbacks=fallbacks,
        cycles=cycles,
        ranked_related=ranked_related,
    )
