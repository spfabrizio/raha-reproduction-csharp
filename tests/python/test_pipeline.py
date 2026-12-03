"""Regression tests for generalized discovery and independent certification."""
import json
import itertools
from pathlib import Path

import networkx as nx
import numpy as np
import pytest

from raha_python.core import PathModel, ProbabilityBudget, load_topology
from raha_python.pipeline import discover, read_probabilities, verify_solver, verify_witness

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent / 'fixtures'


def test_ranked_multiple_backups():
    g=nx.DiGraph()
    for middle in 'bcde':
        g.add_edge('a',middle,capacity=1)
        g.add_edge(middle,'z',capacity=1)
    m=PathModel(g,2,2)
    p,b=m.paths('a','z')
    assert len(p)==len(b)==2
    assert m.active('a','z',frozenset())==p
    assert m.active('a','z',frozenset([p[0][0]]))==(p[1],b[0])
    assert m.active('a','z',frozenset([p[0][0],p[1][0]]))==b
    assert m.active('a','z',frozenset([p[0][0],b[0][0]]))==(p[1],b[1])


def test_heterogeneous_probabilities(tmp_path):
    g=nx.DiGraph()
    g.add_edge('a','b',capacity=2)
    g.add_edge('b','a',capacity=1)
    m=PathModel(g)
    f=tmp_path/'p.csv'
    f.write_text('source,target,probability\nb,a,0.2\na,b,0.1\n')
    p=read_probabilities(m,'scenario',filename=f)
    assert list(p)==[.1,.2]
    budget=ProbabilityBudget(p,.15,'scenario',2)
    assert budget.max_count()==1
    assert budget.capacity_bound(m.cap)==pytest.approx(4/3)
    assert budget.feasible([1]) and not budget.feasible([0])
    f.write_text('source,target,probability\na,b,0.1\na,b,0.2\n')
    with pytest.raises(ValueError): read_probabilities(m,'scenario',filename=f)
    with pytest.raises(ValueError): read_probabilities(m,'failure',uniform=1e-12)
    with pytest.raises(ValueError): read_probabilities(m,'count',uniform=.1)


@pytest.mark.parametrize('backup',[1,2])
def test_b4_congestion_witness(backup):
    m=PathModel(load_topology(ROOT/'Topologies/b4-teavar.json'),8,backup)
    b=ProbabilityBudget(np.full(len(m.edges),.25),.1,'failure',1)
    w,pool=discover(m,b,dict.fromkeys(m.g,0),all_pairs=True)
    assert w['status']=='certified' and w['degradation']==pytest.approx(1)
    assert w['damaged']>0
    assert set(w['demands'])==set(pool)
    assert verify_witness(m,b,w['demands'],w['failed'],.5)[-1]


def test_infeasible_and_zero_budget():
    m=PathModel(load_topology(ROOT/'Topologies/b4-teavar.json'))
    for p,t,status in [(.6,.1,'infeasible'),(.001,.1,'certified')]:
        b=ProbabilityBudget(np.full(len(m.edges),p),t,'scenario')
        w,pool=discover(m,b,dict.fromkeys(m.g,0))
        assert w['status']==status and not pool
        if status=='certified': assert w['upper_bound']==0


def test_uncertified_witness_is_not_promoted():
    # Demand cap far below one edge's capacity: upper bound is not attainable.
    g=nx.DiGraph();g.add_edge('a','b',capacity=10)
    m=PathModel(g,1,0)
    b=ProbabilityBudget([0],mode='count',max_failures=1)
    w,pool=discover(m,b,dict.fromkeys(g,0),demand_cap=.1,all_pairs=False)
    assert w['status']=='lower_bound' and w['degradation']==pytest.approx(.1)
    assert not verify_witness(m,b,w['demands'],w['failed'],.1)[-1]
    assert ('a','b') in pool


def export(model,pairs):
    result=[]
    for s,t in pairs:
        paths=[[s]+[model.edges[i][1] for i in p] for p in sum(model.paths(s,t),())]
        result.append(dict(source=s,target=t,paths=paths))
    return result


def test_generic_verifier_on_archived_cogentco_result():
    m=PathModel(load_topology(),4,1)
    b=ProbabilityBudget(np.full(len(m.edges),.6),.1,'failure')
    r=json.loads((FIXTURES/'p0.6-T0.1-r1.json').read_text())
    pairs={(str(d['source']),str(d['target'])) for d in r['demands']}
    # The eight relevant paths are also covered by the saved C# path audit.
    audited=json.loads((FIXTURES/'paths-restricted.json').read_text())
    paths=[dict(source=s,target=t,paths=audited[f'{s}:{t}']) for s,t in sorted(pairs)]
    v=verify_solver(m,b,r,paths,pairs,.5,-1,.6)
    assert v['global_certificate'] and v['verified_gap']==pytest.approx(4)
    with pytest.raises(ValueError): verify_solver(m,b,{**r,'degradation':5},paths,pairs,.5,-1,.6)
    with pytest.raises(ValueError): verify_solver(m,b,r,paths[:-1],pairs,.5,-1,.6)


def test_generic_verifier_nonzero_failed_throughput():
    # Construct a B4 result to exercise the verification logic, not a C# solve.
    m=PathModel(load_topology(ROOT/'Topologies/b4-teavar.json'),8,2)
    b=ProbabilityBudget(np.full(len(m.edges),.25),.1,'failure',1)
    w,pairs=discover(m,b,dict.fromkeys(m.g,0),all_pairs=True)
    r=dict(nodes=len(m.g),edges=len(m.edges),primary=8,backup=2,clusters=0,maxFailures=1,
           meanCapacity=m.scale,demandUB=m.scale*.5,uniformProbability=.25,probabilityFile=None,
           failureThreshold=.1,scenarioThreshold=-1,healthy=w['healthy']*m.scale,
           unhealthy=w['damaged']*m.scale,degradation=w['degradation'],
           failedEdges=[dict(source=m.edges[i][0],target=m.edges[i][1]) for i in w['failed']],
           demands=[dict(source=s,target=t,value=v*m.scale) for (s,t),v in w['demands'].items()])
    v=verify_solver(m,b,r,export(m,pairs),set(pairs),.5,1,.25)
    assert v['global_certificate'] and v['verified_failed']>0
    with pytest.raises(ValueError): verify_solver(m,b,{**r,'unhealthy':0},export(m,pairs),set(pairs),.5,1,.25)
