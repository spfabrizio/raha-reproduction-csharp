"""Topology-independent candidate discovery and independent TE certificates.

One directed LAG is one failure unit. All throughput values are normalized
by mean capacity. Clustering is a discovery heuristic, not a C# restriction.
"""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from .core import PathModel, ProbabilityBudget, local_pairs, search


def require(condition, message):
    if not condition:
        raise ValueError(message)


def close(a, b):
    return math.isclose(a, b, rel_tol=1e-7, abs_tol=1e-6)


def read_probabilities(model, mode, uniform=None, filename=None):
    """Strict CSV mapping by directed edge, matching the C# probability input."""
    if mode == 'count':
        require(uniform is None and filename is None, 'Count mode takes no probabilities')
        return np.zeros(len(model.edges))
    require((uniform is None) != (filename is None), 'Supply exactly one probability source')
    if filename is not None:
        values = {}
        with Path(filename).open(newline='') as f:
            reader = csv.DictReader(f)
            require(reader.fieldnames == ['source', 'target', 'probability'], 'Expected source,target,probability CSV')
            for row in reader:
                edge = row['source'].strip(), row['target'].strip()
                require(edge not in values, f'Duplicate probability: {edge}')
                values[edge] = float(row['probability'])
        require(set(values) == set(model.edges), 'CSV must cover exactly all directed LAGs')
        p = np.array([values[e] for e in model.edges])
    else:
        p = np.full(len(model.edges), uniform)
    # C# logarithms clamp p and 1-p at 1e-10; reject values outside that
    # range rather than certify a different probability model.
    require(np.all(np.isfinite(p)) and np.all((p >= 1e-10) & (p <= 1-1e-10)),
            'Probabilities must lie in [1e-10, 1-1e-10] for C# parity')
    return p


def discover(model, budget, clusters, demand_cap=.5, tries=24, seed=0,
             all_pairs=False, cut_trials=24):
    """Connectivity search followed by bounded, lazy ingress/egress packing.

    Return a feasible Python witness and a pool for restricted-solver expansion.
    No claim of exhaustive candidate discovery is made.
    """
    best = search(model, budget, clusters, demand_cap=demand_cap, tries=tries,
                  seed=seed, all_pairs=all_pairs, milp_seconds=0)
    upper, k = best['upper_bound'], budget.max_count()
    if k is None or k == 0 or best['status'] == 'certified':
        return best, sorted(best['demands'])
    pairs = (sorted((s, t) for s in model.g for t in model.g if s != t)
             if all_pairs else local_pairs(model))
    groups = {}
    for pair in pairs:
        for end in (0, 1):
            groups.setdefault((pair[end], end), []).append(pair)
    rng = np.random.default_rng(seed)
    failures = {tuple(best['failed']), tuple(sorted(map(int, budget.order[:k])))}
    # Exhaust singles for small graphs; limit larger graphs to high-priority
    # links and sample multi-failure sets. All proposed sets are checked.
    singles = budget.order if len(model.edges) <= 100 else budget.order[:cut_trials]
    failures.update((int(i),) for i in singles)
    for _ in range(cut_trials):
        failures.add(tuple(sorted(map(int, rng.choice(len(model.edges), k, replace=False)))))
    packs = {}
    tested = 0
    for failed in sorted(failures):
        if not budget.feasible(failed):
            continue
        keys = sorted({(model.edges[i][0], 0) for i in failed} |
                      {(model.edges[i][1], 1) for i in failed})
        for key in keys:
            if key not in packs:
                _, packs[key], _ = model.pack({pair: demand_cap for pair in groups.get(key, [])}, return_flows=True)
        combined = {pair: demand_cap for key in keys for pair in packs[key]}
        _, packed, _ = model.pack(combined, return_flows=True)
        for d in [packed] + [packs[key] for key in keys]:
            h, u, gap = model.degradation(d, failed)
            tested += 1
            if gap > best['degradation'] + 1e-8:
                best.update(demands=d, failed=list(failed), healthy=h, damaged=u, degradation=gap)
            if gap >= upper - 1e-7:
                break
        if best['degradation'] >= upper - 1e-7:
            break
    best['cut_evaluations'] = tested
    best['status'] = 'certified' if best['degradation'] >= upper - 1e-7 else 'lower_bound'
    # Keep useful candidates first, then remaining reachable pairs from the
    # discovery scope; the runner caps how many are sent to the solver.
    selected = sorted(best['demands'])
    if best['status'] == 'certified':
        # Even a Python certificate may fail on a different KSP tie order.
        return best, selected
    keys = {(model.edges[i][0], 0) for i in best['failed']} | {(model.edges[i][1], 1) for i in best['failed']}
    preferred = sorted({pair for key in keys for pair in groups.get(key, [])})
    seen = set(selected)
    pool = selected + [p for p in preferred if p not in seen]
    seen.update(pool)
    pool += [p for p in pairs if p not in seen]
    return best, pool


def verify_witness(model, budget, demands, failed, demand_cap):
    """Recompute both traffic LPs; never trust a claimed objective or status."""
    require(len(set(failed)) == len(failed) and all(0 <= i < len(model.edges) for i in failed), 'Invalid failed edges')
    require(budget.feasible(failed), 'Failure budget violated')
    require(all(math.isfinite(v) and 0 < v <= demand_cap + 1e-8 for v in demands.values()), 'Invalid demand cap')
    h, u, gap = model.degradation(demands, failed)
    upper = budget.capacity_bound(model.cap)
    require(upper is not None and gap >= -1e-6 and gap <= upper + 1e-6, 'Invalid degradation bound')
    return h, u, gap, upper, close(gap, upper)


def verify_solver(model, budget, result, raw_paths, selected, demand_cap, max_failures,
                  uniform=None, probability_file=None):
    """Independently check C# settings, actual route set, demands and objective.

    Equal-hop KSP ties may differ; verify the actual C# routes and record ties.
    """
    r = result
    require((r['nodes'], r['edges'], r['primary'], r['backup'], r['clusters']) ==
            (len(model.g), len(model.edges), model.primary, model.backup, 0), 'Solver settings mismatch')
    require(r['maxFailures'] == max_failures and close(r['meanCapacity'], model.scale)
            and close(r['demandUB'], demand_cap * model.scale), 'Solver capacity/count mismatch')
    require(r['uniformProbability'] == (-1 if uniform is None else uniform), 'Uniform probability mismatch')
    require((Path(r['probabilityFile']).resolve() if r['probabilityFile'] else None) ==
            (Path(probability_file).resolve() if probability_file else None), 'Probability file mismatch')
    for field, mode in [('failureThreshold', 'failure'), ('scenarioThreshold', 'scenario')]:
        require(r[field] == (budget.threshold if budget.mode == mode else -1), 'Probability mode mismatch')
    exported = {}
    mismatches = 0
    for entry in raw_paths:
        pair = str(entry['source']), str(entry['target'])
        require(pair not in exported and pair in selected, 'Unexpected/duplicate path pair')
        paths = []
        for raw in entry['paths']:
            path = list(map(str, raw))
            require(len(path) >= 2 and (path[0], path[-1]) == pair and len(set(path)) == len(path), 'Invalid path')
            paths.append(tuple(model.edge_index[e] for e in zip(path, path[1:])))
        expected = sum(model.paths(*pair), ())
        require(len(set(paths)) == len(paths) and [len(x) for x in paths] == [len(x) for x in expected],
                'Exported routes are not K shortest by hop count')
        mismatches += tuple(paths) != expected
        exported[pair] = (tuple(paths[:model.primary]), tuple(paths[model.primary:]))
    require(set(exported) == set(selected), 'Incomplete path export')
    actual = PathModel(model.g, model.primary, model.backup)
    actual.paths = lambda s, t: exported[s, t]
    failed = [model.edge_index[str(e['source']), str(e['target'])] for e in r['failedEdges']]
    demands = {}
    for d in r['demands']:
        pair = str(d['source']), str(d['target'])
        require(pair in exported and pair not in demands, 'Unexpected/duplicate demand')
        demands[pair] = float(d['value']) / model.scale
    h, u, gap, upper, cert = verify_witness(actual, budget, demands, failed, demand_cap)
    require(close(h, r['healthy']/model.scale) and close(u, r['unhealthy']/model.scale)
            and close(gap, r['degradation']), 'Independent LP disagrees with C#')
    return dict(verified_gap=gap, upper_bound=upper, global_certificate=cert,
                route_tie_mismatches=mismatches, verified_healthy=h, verified_failed=u)
