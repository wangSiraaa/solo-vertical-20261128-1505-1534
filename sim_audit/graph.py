"""Ordering-constraint graph and the appointment guarantee math.

An edge ``winner -> loser`` means every legal complete ranking must place the
winner ahead of the loser (smaller rank index).  The committee's question for a
designated pair (challenger ``c``, incumbent ``i``) is:

    g(c, i) = min over ALL topological orders O of (pos_O(i) - pos_O(c))

``g`` is the smallest lead the challenger can ever be forced down to; the
committee may hand over the seat only when ``g >= required_lead``.  The same
optimization returns one canonical optimal complete ranking (a legal witness
that attains the guarantee).

N is at most the season size (the复核 season has 20 teams), so an exact
O(N * 2**N) subset DP is cheap and avoids heuristic ordering claims.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

INF = 10**18


class CyclicConstraintError(ValueError):
    def __init__(self, cycles: list[list[dict[str, Any]]]):
        self.cycles = cycles
        super().__init__(f"constraint graph has {len(cycles)} cycle(s)")


@dataclass
class ConstraintGraph:
    teams: list[str]
    edges: list[dict[str, Any]]
    index: dict[str, int]
    adj: dict[str, set[str]]
    preds: dict[str, set[str]]
    edge_by_pair: dict[tuple[str, str], list[dict[str, Any]]]

    @property
    def n(self) -> int:
        return len(self.teams)

    def edge_records(self, u: str, v: str) -> list[dict[str, Any]]:
        return self.edge_by_pair.get((u, v), [])


def build_graph(teams: list[str], constraints: list[dict[str, Any]]) -> ConstraintGraph:
    if len(set(teams)) != len(teams):
        raise ValueError("roster contains duplicate team ids")
    index = {t: i for i, t in enumerate(teams)}
    adj = {t: set() for t in teams}
    preds = {t: set() for t in teams}
    edge_by_pair: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in constraints:
        w, l = e["winner"], e["loser"]
        if w not in index or l not in index:
            raise ValueError(f"constraint references unknown team: {w}->{l}")
        adj[w].add(l)
        preds[l].add(w)
        edge_by_pair.setdefault((w, l), []).append(e)
    return ConstraintGraph(teams=list(teams), edges=list(constraints), index=index,
                          adj=adj, preds=preds, edge_by_pair=edge_by_pair)


def find_cycles(graph: ConstraintGraph, *, limit: int = 64) -> list[list[dict[str, Any]]]:
    """Enumerate simple cycles, each as the ordered edge records around it.

    Each cycle is reported once, canonicalized by its smallest team index.
    A 2-cycle from two reciprocal matches is reported with both source matches,
    which is exactly the conflict evidence the desk must name.
    """
    cycles: list[list[dict[str, Any]]] = []
    seen: set[frozenset[str]] = set()
    teams = graph.teams

    def edges_between(u: str, v: str) -> list[dict[str, Any]]:
        return graph.edge_records(u, v)

    for start_i, start in enumerate(teams):
        # Restrict the DFS to vertices with index >= start_i so each cycle is
        # discovered from its minimum-index vertex only.
        stack_nodes = [start]
        stack_edges: list[dict[str, Any]] = []
        visited = {start}

        def dfs(u: str) -> None:
            if len(cycles) >= limit:
                return
            for v in sorted(graph.adj[u], key=lambda t: graph.index[t]):
                if graph.index[v] < start_i:
                    continue
                for edge in edges_between(u, v):
                    if v == start:
                        cycle_edges = list(stack_edges) + [edge]
                        key = frozenset(e.get("edge_id", f"{e['match_id']}:{e['winner']}>{e['loser']}")
                                      for e in cycle_edges)
                        if key not in seen:
                            seen.add(key)
                            cycles.append(cycle_edges)
                    elif v not in visited:
                        visited.add(v)
                        stack_nodes.append(v)
                        stack_edges.append(edge)
                        dfs(v)
                        stack_edges.pop()
                        stack_nodes.pop()
                        visited.discard(v)

        dfs(start)
    return cycles


def cycle_reports(graph: ConstraintGraph) -> list[dict[str, Any]]:
    reports = []
    for i, cycle_edges in enumerate(find_cycles(graph), start=1):
        path_teams = []
        for e in cycle_edges:
            if not path_teams or path_teams[-1] != e["winner"]:
                path_teams.append(e["winner"])
        if cycle_edges:
            path_teams.append(cycle_edges[-1]["loser"])
        reports.append({
            "cycle_id": f"CYCLE-{i:03d}",
            "teams": path_teams,
            "conflicting_matches": [
                {
                    "edge_id": e.get("edge_id"),
                    "match_id": e["match_id"],
                    "fixture_id": e.get("fixture_id"),
                    "pair": [e["winner"], e["loser"]],
                    "source_tally": e.get("source_tally"),
                    "evidence_hash": e.get("evidence_hash"),
                }
                for e in cycle_edges
            ],
        })
    return reports


def _available_mask(graph: ConstraintGraph, mask: int) -> list[int]:
    avail = []
    for t, i in graph.index.items():
        if mask >> i & 1:
            continue
        if all((graph.index[p] in _bits(mask)) for p in graph.preds[t]):
            avail.append(i)
    return avail


def _bits(mask: int) -> set[int]:
    out = set()
    while mask:
        low = mask & -mask
        out.add(low.bit_length() - 1)
        mask ^= low
    return out


def min_guaranteed_lead(
    graph: ConstraintGraph, challenger: str, incumbent: str
) -> dict[str, Any]:
    """Exact minimum of ``pos(incumbent) - pos(challenger)`` over topo orders.

    Returns the guarantee and a lexicographically-smallest optimal complete
    ranking under the roster order (deterministic witness shared by the two
    voucher routes when their constraint subsets are pair-sufficient).
    """
    if challenger not in graph.index or incumbent not in graph.index:
        raise ValueError("pair teams must both be on the roster")
    if challenger == incumbent:
        raise ValueError("challenger and incumbent must be distinct")

    n = graph.n
    size = 1 << n
    full = size - 1
    c_idx = graph.index[challenger]
    i_idx = graph.index[incumbent]
    # Weight of placing team v at position p: +p for incumbent, -p challenger.
    weight = [0] * n
    weight[i_idx] = 1
    weight[c_idx] = -1

    # f[mask] = minimum remaining weighted cost when `mask` is already placed.
    f = [INF] * size
    f[full] = 0
    for mask in range(full - 1, -1, -1):
        p = mask.bit_count() + 1
        best = INF
        placed = _bits(mask)
        for t, idx in graph.index.items():
            if idx in placed:
                continue
            if not all(graph.index[pr] in placed for pr in graph.preds[t]):
                continue
            cand = weight[idx] * p + f[mask | (1 << idx)]
            if cand < best:
                best = cand
        f[mask] = best

    guarantee = f[0]
    if guarantee >= INF // 2:
        raise CyclicConstraintError(cycle_reports(graph))

    # Reconstruct the lexicographically smallest optimal order (roster order is
    # the tie-break preference), staying on an optimal DP path.
    order_idx: list[int] = []
    mask = 0
    cur_cost = 0
    while mask != full:
        p = mask.bit_count() + 1
        chosen = None
        for idx, team in enumerate(graph.teams):  # roster order = lex preference
            if mask >> idx & 1:
                continue
            if not all(graph.index[pr] in _bits(mask) for pr in graph.preds[team]):
                continue
            add = weight[idx] * p
            if cur_cost + add + f[mask | (1 << idx)] == guarantee:
                chosen = idx
                break
        if chosen is None:  # pragma: no cover - DP consistency guard
            raise RuntimeError("witness reconstruction failed")
        order_idx.append(chosen)
        cur_cost += weight[chosen] * p
        mask |= 1 << chosen

    witness = [graph.teams[i] for i in order_idx]
    pos_c = order_idx.index(c_idx) + 1
    pos_i = order_idx.index(i_idx) + 1
    return {
        "guaranteed_lead": guarantee,
        "witness_order": witness,
        "witness_positions": {challenger: pos_c, incumbent: pos_i},
        "witness_lead": pos_i - pos_c,
        "all_orders_satisfy": guarantee,  # min over orders equals the universal floor
    }


def forced_relations(graph: ConstraintGraph) -> dict[str, list[list[str]]]:
    """Transitive reachability: pairs whose ahead/behind order is forced."""
    forced: list[list[str]] = []
    for src in graph.teams:
        seen: set[str] = set()
        stack = list(graph.adj[src])
        while stack:
            v = stack.pop()
            if v in seen:
                continue
            seen.add(v)
            forced.append([src, v])
            stack.extend(graph.adj[v])
    return {"forced_ahead_pairs": forced, "count": len(forced)}


def interchangeable_pairs(graph: ConstraintGraph) -> list[list[str]]:
    """Pairs with no reachability either way: their relative order can flip."""
    forced = {tuple(p) for p in forced_relations(graph)["forced_ahead_pairs"]}
    out: list[list[str]] = []
    for i, a in enumerate(graph.teams):
        for b in graph.teams[i + 1:]:
            if (a, b) in forced or (b, a) in forced:
                continue
            out.append([a, b])
    return out


def weak_components(graph: ConstraintGraph) -> list[set[str]]:
    """Undirected connected components of the constraint graph."""
    seen: set[str] = set()
    comps: list[set[str]] = []
    undirected: dict[str, set[str]] = {t: set() for t in graph.teams}
    for e in graph.edges:
        undirected[e["winner"]].add(e["loser"])
        undirected[e["loser"]].add(e["winner"])
    for t in graph.teams:
        if t in seen:
            continue
        comp: set[str] = set()
        stack = [t]
        while stack:
            v = stack.pop()
            if v in comp:
                continue
            comp.add(v)
            stack.extend(undirected[v] - comp)
        seen |= comp
        comps.append(comp)
    return comps


def pair_necessary_edges(
    graph: ConstraintGraph, challenger: str, incumbent: str
) -> list[dict[str, Any]]:
    """Edges in the weak components touching either designated team.

    Edges in disconnected components cannot change the two teams' attainable
    positions or the joint minimum lead; this is the minimal honest "necessary
    matches" projection for a single-pair voucher.  The caller re-checks that
    solving the projected graph reproduces the full-graph guarantee.
    """
    comps = weak_components(graph)
    relevant: set[str] = set()
    for comp in comps:
        if challenger in comp or incumbent in comp:
            relevant |= comp
    return [e for e in graph.edges if e["winner"] in relevant and e["loser"] in relevant]


def verify_witness(graph: ConstraintGraph, order: list[str], challenger: str, incumbent: str) -> dict[str, Any]:
    """Independently check a proposed complete ranking: roster coverage, every
    constraint respected, and its actual lead for the pair."""
    problems: list[str] = []
    if list(order) != sorted(order, key=lambda t: graph.index.get(t, -1)) and set(order) != set(graph.teams):
        pass
    if len(order) != graph.n or set(order) != set(graph.teams) or len(set(order)) != len(order):
        problems.append("witness is not a complete permutation of the roster")
    pos = {t: i + 1 for i, t in enumerate(order)}
    for e in graph.edges:
        if pos.get(e["winner"], 0) >= pos.get(e["loser"], 0):
            problems.append(f"witness violates constraint {e['winner']}>{e['loser']} from {e['match_id']}")
    if challenger in pos and incumbent in pos:
        lead = pos[incumbent] - pos[challenger]
    else:
        lead = None
        problems.append("pair teams missing from witness")
    return {"legal": not problems, "problems": problems, "lead": lead,
            "positions": {challenger: pos.get(challenger), incumbent: pos.get(incumbent)}}
