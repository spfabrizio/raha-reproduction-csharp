"""Path-based Raha model in normalized capacity units (1 = 1000 traffic units).

The LP evaluator is exact for supplied demands and failure sets. The adversarial
search uses feasible witnesses and a capacity upper bound, not MetaOpt's full
bilevel solver. All directed LAGs are independent failure units.
"""
from __future__ import annotations

import json
import math
from functools import lru_cache
from itertools import islice
from pathlib import Path

import networkx as nx
import numpy as np
from scipy.optimize import linprog, milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix
from sklearn.cluster import KMeans
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[1]


def load_topology(path=ROOT / 'Topologies/Cogentco.json'):
    data = json.loads(Path(path).read_text())
    g = nx.DiGraph()
    g.add_nodes_from((str(n['id']), {k:v for k,v in n.items() if k != 'id'}) for n in sorted(data['nodes'], key=lambda n: str(n['id'])))
    for e in sorted(data['links'], key=lambda e:(str(e['source']), str(e['target']))):
        u,v = str(e['source']), str(e['target'])
        if g.has_edge(u,v):
            raise ValueError('Duplicate directed LAG')
        g.add_edge(u,v,capacity=float(e['capacity']))
    return g


def spectral_clusters(g, count=8, seed=0):
    """Normalized spectral clustering, as in the supplied MetaOpt utility."""
    nodes = list(g)
    w = nx.to_numpy_array(g.to_undirected(), nodelist=nodes, weight='capacity')
    degree = w.sum(axis=1)
    inv = np.divide(1, np.sqrt(degree), out=np.zeros_like(degree), where=degree>0)
    lap = np.eye(len(nodes)) - inv[:,None]*w*inv[None,:]
    with threadpool_limits(limits=1):
        _, v = np.linalg.eigh(lap)
        u = v[:,:count]
        u /= np.maximum(np.linalg.norm(u,axis=1,keepdims=True),1e-15)
        labels = KMeans(n_clusters=count,n_init=100,random_state=seed).fit_predict(u)
    # Canonicalize arbitrary KMeans labels for deterministic traversal.
    groups = sorted([sorted(n for n,l in zip(nodes,labels) if l==i) for i in range(count)])
    return {n:i for i,group in enumerate(groups) for n in group}


class PathModel:
    def __init__(self,g,primary=4,backup=1):
        if primary<1 or backup<0:
            raise ValueError('Requires at least one primary and nonnegative backups')
        self.g=g
        self.primary=primary
        self.backup=backup
        self.edges=list(g.edges())
        self.edge_index={e:i for i,e in enumerate(self.edges)}
        self.scale=float(np.mean([g.edges[e]['capacity'] for e in self.edges]))
        self.cap=np.array([g.edges[e]['capacity']/self.scale for e in self.edges])
        if not np.all(np.isfinite(self.cap)) or np.any(self.cap<=0):
            raise ValueError('Capacities must be finite and positive')

    @lru_cache(maxsize=None)
    def paths(self,s,t):
        try:
            paths=tuple(tuple(self.edge_index[e] for e in zip(p,p[1:])) for p in islice(nx.shortest_simple_paths(self.g,s,t),self.primary+self.backup))
        except nx.NetworkXNoPath:
            return (),()
        return paths[:self.primary],paths[self.primary:]

    def active(self,s,t,failed):
        p,b=self.paths(s,t)
        return tuple(x for x in p+b if failed.isdisjoint(x))[:self.primary]

    def pack(self, demands, failed=(), return_flows=False, minimums=None):
        """Maximize total met demand, respecting shared directed capacities.

        demands is {(source,target): upper bound}, in normalized units.
        """
        failed=frozenset(failed)
        minimums=minimums or {}
        if not failed.issubset(range(len(self.edges))):
            raise ValueError('Unknown failed LAG')
        pairs=[]
        for (s,t),d in sorted(demands.items()):
            if s==t or s not in self.g or t not in self.g or not math.isfinite(d) or d<0:
                raise ValueError('Invalid demand')
            if d>1e-12:
                pairs.append(((s,t),d))
        rows=[]; cols=[]; paths=[]; owner=[]
        m=len(self.edges)
        for i,((s,t),d) in enumerate(pairs):
            for p in self.active(s,t,failed):
                j=len(paths); paths.append(p); owner.append(i)
                rows.extend([m+i,*p]); cols.extend([j]*(1+len(p)))
        if not paths:
            return (0.,{},[]) if return_flows else 0.
        a=coo_matrix((np.ones(len(rows)),(rows,cols)),shape=(m+len(pairs),len(paths))).tocsc()
        cap=self.cap.copy()
        if failed: cap[list(failed)]=0
        rhs=np.r_[cap,[d for _,d in pairs]]
        if minimums:
            from scipy.sparse import vstack
            fixed=[(i,minimums[pair]) for i,(pair,_) in enumerate(pairs) if pair in minimums]
            a=vstack([a,-a[[m+i for i,_ in fixed],:]],format='csc')
            rhs=np.r_[rhs,[-d for _,d in fixed]]
        sol=linprog(-np.ones(len(paths)),A_ub=a,b_ub=rhs,bounds=(0,None),method='highs')
        if not sol.success or np.max(a@sol.x-rhs)>1e-7 or np.min(sol.x)<-1e-7:
            raise RuntimeError(f'Traffic LP failed: {sol.message}')
        if not return_flows: return float(-sol.fun)
        served={}; flows=[]
        for i,p,x in zip(owner,paths,sol.x):
            if x>1e-9:
                pair=pairs[i][0]; served[pair]=served.get(pair,0.)+float(x)
                flows.append({'pair':list(pair),'edges':[list(self.edges[e]) for e in p],'flow':float(x)})
        return float(-sol.fun),served,flows

    def degradation(self,demands,failed):
        healthy=self.pack(demands); damaged=self.pack(demands,failed)
        return healthy,damaged,healthy-damaged


class ProbabilityBudget:
    """Log-domain independent probabilities: exact scenario or failure-only.

    A count-only budget deliberately omits probability. For scenario probability
    p>0.5 is supported: failing that edge makes the exact scenario more likely.
    """
    def __init__(self, probabilities, threshold=None, mode='count', max_failures=None):
        self.p=np.asarray(probabilities,dtype=float)
        if not np.all(np.isfinite(self.p)) or np.any((self.p<0)|(self.p>1)):
            raise ValueError('Invalid probabilities')
        if mode not in ('count','failure','scenario'):
            raise ValueError('Invalid probability mode')
        if mode!='count' and (threshold is None or not 0<threshold<=1):
            raise ValueError('Probability threshold must be in (0,1]')
        if max_failures is not None and max_failures<0:
            raise ValueError('Negative failure cap')
        self.mode=mode; self.threshold=threshold
        self.limit=len(self.p) if max_failures is None else min(max_failures,len(self.p))
        self.order=list(np.argsort(-self.p,kind='stable'))

    def log_probability(self,failed):
        failed=frozenset(failed)
        mask=np.zeros(len(self.p),dtype=bool)
        if failed: mask[list(failed)]=True
        terms=self.p[mask] if self.mode=='failure' else np.where(mask,self.p,1-self.p)
        with np.errstate(divide='ignore'):
            return float(np.log(terms).sum())

    def feasible(self,failed):
        failed=frozenset(failed)
        return len(failed)<=self.limit and (self.mode=='count' or self.log_probability(failed)>=math.log(self.threshold)-1e-10)

    def max_count(self):
        """Exact maximum feasible cardinality: for each k, largest p's win.

        Returns None if even the most probable allowed scenario is infeasible.
        """
        if self.mode=='count': return self.limit
        for k in range(self.limit,-1,-1):
            if self.feasible(self.order[:k]): return k
        return None

    def capacity_bound(self,cap):
        k=self.max_count()
        return None if k is None else float(sum(sorted(cap,reverse=True)[:k]))


def bridge_arcs(model):
    bridges={frozenset(e) for e in nx.bridges(model.g.to_undirected())}
    return [i for i,e in enumerate(model.edges) if frozenset(e) in bridges]


def local_pairs(model):
    """All ordered endpoint pairs at hop distance <=2 (not all OD pairs)."""
    return sorted((s,t) for s in model.g for t in nx.single_source_shortest_path_length(model.g,s,cutoff=2) if s!=t)


def disconnected_witness(model,failed,clusters,demand_cap=.5,pairs=None):
    """Adversarial traffic from OD pairs with no eligible surviving path.

    Process all 8x8 ordered cluster blocks; preserve earlier chosen demands
    and optimize each new block against full graph capacity. A final global
    packing LP over the same candidate set can only improve the witness.
    """
    failed=frozenset(failed)
    if not failed: return {},0.,0
    # Pre-filter by connectivity/path eligibility; local OD pairs suffice for
    # many cuts, but --all-pairs lets the caller broaden this candidate space.
    candidates={pair:demand_cap for pair in (local_pairs(model) if pairs is None else pairs)
                if model.paths(*pair)[0] and not model.active(*pair,failed)}
    blocks={}
    for pair,d in candidates.items():
        blocks.setdefault((clusters[pair[0]],clusters[pair[1]]),{})[pair]=d
    # Coordinate demand assignment: preserve previously served demand by
    # accepting additions only if the combined vector is fully healthy-feasible.
    chosen={}
    for block in sorted(blocks):
        _,chosen,_=model.pack({**chosen,**blocks[block]},return_flows=True,minimums=chosen)
    # Global refinement: exact healthy packing on disconnected candidate set.
    total,refined,_=model.pack(candidates,return_flows=True)
    if total+1e-8>=sum(chosen.values()): chosen=refined
    return chosen,float(sum(chosen.values())),len(candidates)


def search(model,budget,clusters,demand_cap=.5,tries=12,seed=0,all_pairs=False,milp_seconds=0):
    """Search probability-feasible failures; certify optimum when bound met."""
    upper=budget.capacity_bound(model.cap); k=budget.max_count()
    if k is None:
        return {'status':'infeasible','upper_bound':None,'degradation':None,'failed':[], 'demands':{},'evaluations':0}
    if k==0:
        return {'status':'certified','upper_bound':0.,'degradation':0.,'healthy':0.,'damaged':0.,'failed':[], 'demands':{},'evaluations':0}
    rng=np.random.default_rng(seed)
    bridges=bridge_arcs(model); others=[e for e in range(len(model.edges)) if e not in bridges]
    pairs=sorted((s,t) for s in model.g for t in model.g if s!=t) if all_pairs else local_pairs(model)
    # Prefer independent, high-capacity bridge cuts. Avoid sharing endpoints
    # where possible, to give half-capacity demands room on adjacent arcs.
    def candidate(attempt):
        if attempt==0:
            ordered=sorted(bridges,key=lambda i:(-budget.p[i],i))+sorted(others,key=lambda i:(-budget.p[i],i))
        elif attempt==1:
            return tuple(sorted(map(int,budget.order[:k])))
        else:
            ordered=list(rng.permutation(bridges))+list(rng.permutation(others))
        selected=[]; used=set()
        # Scenario with p>0.5 can require failures before becoming feasible;
        # use most probable cardinality-k scenario as a guaranteed fallback.
        for unique in (True,False):
            for i in ordered:
                i=int(i)
                if i in selected: continue
                u,v=model.edges[i]
                if unique and ({u,v}&used): continue
                trial=selected+[i]
                if len(trial)>k: break
                if budget.feasible(trial):
                    selected=trial; used.update((u,v))
                if len(selected)==k: return tuple(sorted(selected))
        if not budget.feasible(selected): return tuple(sorted(map(int,budget.order[:k])))
        return tuple(sorted(selected))
    best=None; seen=set()
    for attempt in range(max(2,tries)):
        f=candidate(attempt)
        if f in seen or not budget.feasible(f): continue
        seen.add(f)
        d,_,n=disconnected_witness(model,f,clusters,demand_cap,pairs)
        healthy,damaged,gap=model.degradation(d,f)
        row={'degradation':gap,'healthy':healthy,'damaged':damaged,'failed':list(f),'demands':d,'candidate_demands':n}
        if best is None or gap>best['degradation']+1e-8: best=row
        if gap>=upper-1e-7: break
    if best is None: raise RuntimeError('No feasible witness generated')
    if best['degradation']<upper-1e-7 and milp_seconds>0:
        refined=joint_disconnected_milp(model,budget,clusters,pairs,demand_cap,milp_seconds)
        if refined is not None and refined['degradation']>best['degradation']+1e-8:
            best=refined
    best.update(status='certified' if best['degradation']>=upper-1e-7 else 'lower_bound',upper_bound=upper,evaluations=len(seen))
    return best


def joint_disconnected_milp(model,budget,clusters,pairs,demand_cap=.5,seconds=5):
    """Joint failure/demand MILP for the disconnected-path witness subclass.

    Binary z_e chooses failures; continuous x_p routes healthy traffic. For
    each OD, total healthy flow <= demand_cap * sum(z_e for e in p), for
    every configured path p (including backup). Thus positive traffic can
    only be assigned to OD pairs with every configured path down. The LP
    capacity constraints are global. Unlike the full Raha bilevel problem,
    this excludes partially served demands and is a lower-bound search.
    """
    n=len(model.edges); rows=[];cols=[];vals=[];lb=[];ub=[];obj=[0.]*n
    def constraint(entries,lower=-np.inf,upper=np.inf):
        r=len(lb);lb.append(lower);ub.append(upper)
        for j,v in entries:
            rows.append(r);cols.append(j);vals.append(v)
    edge_flows=[[] for _ in range(n)]
    for s,t in sorted(pairs,key=lambda pair:(clusters[pair[0]],clusters[pair[1]],pair)):
        prim,backup=model.paths(s,t)
        if not prim: continue
        js=[]
        for path in prim:
            j=len(obj);obj.append(-1.);js.append((j,1.))
            for e in path: edge_flows[e].append((j,1.))
        constraint(js,upper=demand_cap)
        for path in prim+backup:
            constraint(js+[(e,-demand_cap) for e in path],upper=0.)
    for i,flows in enumerate(edge_flows): constraint(flows,upper=model.cap[i])
    constraint([(e,1.) for e in range(n)],upper=budget.limit)
    lower=np.zeros(len(obj));upper=np.full(len(obj),np.inf);upper[:n]=1
    prob=budget.p
    if budget.mode!='count':
        terms=[];constant=0.
        for i,p in enumerate(prob):
            if p==0: upper[i]=0
            elif p==1:
                if budget.mode=='scenario': lower[i]=1
            elif budget.mode=='failure': terms.append((i,math.log(p)))
            else:
                constant+=math.log1p(-p);terms.append((i,math.log(p)-math.log1p(-p)))
        constraint(terms,lower=math.log(budget.threshold)-constant)
    matrix=coo_matrix((vals,(rows,cols)),shape=(len(lb),len(obj))).tocsc()
    sol=milp(obj,integrality=np.r_[np.ones(n),np.zeros(len(obj)-n)],bounds=Bounds(lower,upper),constraints=LinearConstraint(matrix,lb,ub),options={'time_limit':seconds,'mip_rel_gap':.001})
    if sol.x is None: return None
    f=tuple(int(i) for i in np.flatnonzero(sol.x[:n]>.5))
    if not budget.feasible(f): return None
    # Independently solve both TE LPs; never report the MILP's raw objective.
    d,_,count=disconnected_witness(model,f,clusters,demand_cap,pairs)
    healthy,damaged,gap=model.degradation(d,f)
    return dict(degradation=gap,healthy=healthy,damaged=damaged,failed=list(f),demands=d,candidate_demands=count,milp_status=int(sol.status),milp_objective=float(-sol.fun))
