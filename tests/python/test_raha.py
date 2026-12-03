import itertools
import math
import numpy as np
import networkx as nx
import pytest
from raha_python.core import load_topology, PathModel, ProbabilityBudget, spectral_clusters, search, bridge_arcs


def graph(edges):
    g=nx.DiGraph()
    for u,v in edges: g.add_edge(u,v,capacity=1000.)
    return g


def test_topology_and_clusters():
    g=load_topology();m=PathModel(g)
    assert (len(g),len(g.edges),m.scale)==(197,486,1000)
    assert nx.is_strongly_connected(g)
    assert len(bridge_arcs(m))==64
    c=spectral_clusters(g)
    assert set(c)==set(g) and set(c.values())==set(range(8))


def test_direction_and_shared_capacity():
    m=PathModel(graph([('a','b'),('b','a'),('b','c'),('c','b')]))
    d={('a','b'):1.,('a','c'):1.,('b','a'):1.}
    assert m.pack(d)==2.
    assert m.pack(d,[m.edge_index['a','b']])==1.
    assert m.pack({})==0.


def test_backup_activation():
    g=graph([('a','b'),('b','d'),('a','c'),('c','d'),('a','e'),('e','d')]);m=PathModel(g,2,1)
    p,b=m.paths('a','d')
    assert len(p)==2 and len(b)==1
    assert set(m.active('a','d',frozenset()))==set(p)
    f=frozenset([p[0][0]])
    assert set(m.active('a','d',f))=={p[1],b[0]}
    f=frozenset([p[0][0],b[0][0]])
    assert m.active('a','d',f)==(p[1],)


def test_rerouting_uses_same_demands():
    g=graph([('a','b'),('b','d'),('a','c'),('c','d')]);m=PathModel(g,1,1)
    p,b=m.paths('a','d');d={('a','d'):1.}
    assert m.degradation(d,[p[0][0]])==(1.,1.,0.)
    assert m.degradation(d,[p[0][0],b[0][0]])==(1.,0.,1.)


@pytest.mark.parametrize('mode',['count','failure','scenario'])
@pytest.mark.parametrize('threshold',[.1,.01])
def test_probability_cardinality_matches_exhaustive(mode,threshold):
    p=[0.,.2,.7,1.,.5]
    for k in range(6):
        b=ProbabilityBudget(p,threshold,mode,k)
        fs=[f for j in range(k+1) for f in itertools.combinations(range(len(p)),j) if b.feasible(f)]
        assert b.max_count()==max(map(len,fs),default=None)


def test_probability_semantics():
    f=[0,1];p=[.6,.6,.6]
    assert math.exp(ProbabilityBudget(p,.1,'failure').log_probability(f))==pytest.approx(.36)
    assert math.exp(ProbabilityBudget(p,.1,'scenario').log_probability(f))==pytest.approx(.144)
    assert ProbabilityBudget([.6]*486,.1,'failure').max_count()==4
    assert ProbabilityBudget([.6]*486,.01,'failure').max_count()==9
    assert ProbabilityBudget([.6]*486,.1,'scenario').max_count() is None
    assert ProbabilityBudget([.001]*486,.1,'scenario').max_count()==0


def test_certified_search():
    g=graph([('a','b'),('b','a'),('b','c'),('c','b'),('c','d'),('d','c')]);m=PathModel(g)
    b=ProbabilityBudget([0.]*6,mode='count',max_failures=1)
    r=search(m,b,{n:i%2 for i,n in enumerate(g)})
    assert r['status']=='certified' and r['degradation']==1.
    assert all(v<=.5 for v in r['demands'].values())
    assert b.feasible(r['failed'])


def test_reject_invalid_data():
    with pytest.raises(ValueError): ProbabilityBudget([1.1],.1,'failure')
    m=PathModel(graph([('a','b')]))
    with pytest.raises(ValueError): m.pack({('a','b'):-1})
    with pytest.raises(ValueError): m.pack({},[10])


def test_paper_figure_one():
    # Fig. 1 explicitly configures two primary paths per commodity.
    # Use its published topology, capacities and demands, not k-shortest ties.
    g=nx.DiGraph()
    for a,b,cap in [('A','B',5),('A','C',4),('A','D',10),('B','D',8),('C','D',8)]:
        g.add_edge(a,b,capacity=cap);g.add_edge(b,a,capacity=cap)
    m=PathModel(g,2,0)
    def configured(s,t):
        return ((m.edge_index[s,t],),(m.edge_index[s,'A'],m.edge_index['A',t])),()
    m.paths=configured
    for demands,fail,expected in [((12,10),('B','D'),(22,15,7)),((6,5),('C','D'),(11,10,1)),((13,12),('A','D'),(25,16,9))]:
        d={('B','D'):demands[0]/m.scale,('C','D'):demands[1]/m.scale}
        got=m.degradation(d,[m.edge_index[fail]])
        assert tuple(v*m.scale for v in got)==pytest.approx(expected)


def test_joint_milp():
    from raha_python.core import joint_disconnected_milp, local_pairs
    m=PathModel(graph([('a','b'),('b','a'),('b','c'),('c','b')]))
    b=ProbabilityBudget([.6]*4,.1,'failure',1)
    r=joint_disconnected_milp(m,b,{n:0 for n in m.g},local_pairs(m),seconds=5)
    assert r is not None and r['degradation']==pytest.approx(1.)
    assert b.feasible(r['failed'])
