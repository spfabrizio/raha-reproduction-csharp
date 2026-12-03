#!/usr/bin/env python3
"""Generalized Raha discovery -> restricted MetaOpt -> independent LP verification."""
import argparse
import csv
import itertools
import json
import math
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from raha_python.core import PathModel, ProbabilityBudget, load_topology, local_pairs, spectral_clusters
from raha_python.pipeline import discover, read_probabilities, require, verify_solver, verify_witness


def process(cmd, env, log, seconds):
    with log.open('w') as f, subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f,
            stderr=subprocess.STDOUT, start_new_session=True) as proc:
        try:
            return proc.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            return None


def arguments(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--preset', choices=['cogentco', 'b4'], help='Historical synthetic experiment matrix')
    ap.add_argument('--topology', type=Path)
    ap.add_argument('--primary', type=int)
    ap.add_argument('--backup', type=int, nargs='+')
    ap.add_argument('--clusters', type=int, help='Python discovery clusters only; 0 disables')
    ap.add_argument('--max-failures', type=int, nargs='+', help='-1 = unlimited')
    ap.add_argument('--probability-mode', choices=['count', 'failure', 'scenario'])
    ap.add_argument('--probability', type=float, nargs='+', help='Explicit synthetic uniform probability')
    ap.add_argument('--probability-file', type=Path, help='CSV source,target,probability for every directed LAG')
    ap.add_argument('--threshold', type=float, nargs='+')
    ap.add_argument('--demand-cap-ratio', type=float, default=.5)
    ap.add_argument('--candidate-scope', choices=['auto', 'local', 'all'], default='auto')
    ap.add_argument('--max-candidates', type=int, default=256, help='Max active OD pairs in any solver invocation')
    ap.add_argument('--expansions', type=int, default=2, help='Additional restricted solves if no certificate')
    ap.add_argument('--tries', type=int, default=24)
    ap.add_argument('--seed', type=int, default=0)
    ap.add_argument('--timeout', type=int, default=60, help='Requested solver timeout per attempt')
    ap.add_argument('--wall-timeout', type=int, default=90, help='Hard process timeout per attempt')
    ap.add_argument('--threads', type=int, default=4)
    ap.add_argument('--kkt', choices=['sparse', 'dense'], default='sparse')
    ap.add_argument('--repeats', type=int, default=1)
    ap.add_argument('--discover-only', action='store_true')
    ap.add_argument('--output', type=Path, required=True, help='New/empty output directory (no overwrite)')
    a = ap.parse_args(argv)
    presets = {
        'cogentco': dict(topology=ROOT/'Topologies/Cogentco.json', primary=4, backup=[1], clusters=8,
                         max_failures=[-1], probability_mode='failure', probability=[.6,.7], threshold=[.1,.01]),
        'b4': dict(topology=ROOT/'Topologies/b4-teavar.json', primary=8, backup=[1,2], clusters=0,
                   max_failures=[1,2,4,-1], probability_mode='failure', probability=[.25], threshold=[.1,.01,.0001]),
    }
    if a.preset:
        for key, value in presets[a.preset].items():
            if getattr(a, key) is None and not (key == 'probability' and a.probability_file):
                setattr(a, key, value)
    defaults = dict(primary=4, backup=[1], clusters=0, max_failures=[-1], probability_mode='scenario')
    for key, value in defaults.items():
        if getattr(a, key) is None:
            setattr(a, key, value)
    if a.topology is None:
        ap.error('Supply --topology or --preset')
    if min(a.primary,a.max_candidates,a.tries,a.timeout,a.wall_timeout,a.threads,a.repeats) < 1 or min(a.backup)<0 or min(a.max_failures)<-1 or min(a.clusters,a.expansions)<0 or not 0<a.demand_cap_ratio<float('inf'):
        ap.error('Invalid routing/search/demand settings')
    if max(a.backup) >= 10*a.primary:
        ap.error('Backup count exceeds safe range of current MetaOpt path-activation big-M')
    if a.probability_mode == 'count':
        # Presets deliberately supply synthetic probabilities; overriding the
        # mode requires using the explicit topology interface instead.
        if a.threshold is not None or a.probability is not None or a.probability_file is not None:
            ap.error('Count mode does not take probability inputs or thresholds')
    elif (a.probability is None) == (a.probability_file is None) or not a.threshold or any(not 0<t<=1 for t in a.threshold):
        ap.error('Probability mode requires threshold(s) and exactly one probability source')
    a.topology = a.topology.resolve()
    if a.probability_file:
        a.probability_file = a.probability_file.resolve()
    a.output = a.output.resolve()
    return a


def main(argv=None):
    a = arguments(argv)
    # Freeze inputs alongside results; disallow silently overwriting prior runs.
    a.output.mkdir(parents=True, exist_ok=True)
    require(not any(a.output.iterdir()), 'Output directory must be empty')
    raw = json.loads(a.topology.read_text())
    require(all(type(n['id']) in (int,str) for n in raw['nodes']), 'Node IDs must be integer or string')
    ids = [str(n['id']) for n in raw['nodes']]
    require(raw.get('directed', True) is True and not raw.get('multigraph', False), 'Requires a directed simple LAG graph')
    require(len(ids)>=2 and len(set(ids))==len(ids) and bool(raw['links']), 'Invalid nodes/empty links')
    require(all(n and '-CombineWith-' not in n for n in ids), 'Unsupported empty or reserved MetaOpt node ID')
    require(all(type(e['source']) in (int,str) and type(e['target']) in (int,str) and str(e['source']) in ids and str(e['target']) in ids and str(e['source']) != str(e['target']) for e in raw['links']), 'Unknown endpoint or self-loop')
    # MetaOpt's JSON parser rounds capacities to four decimal places.
    # Freeze the same capacity graph for Python and C# to prevent mismatches.
    for edge in raw['links']:
        cap = float(edge['capacity'])
        require(math.isfinite(cap) and cap>0 and round(cap,4)>0, 'Capacities must be finite and positive at MetaOpt precision')
        edge['capacity'] = round(cap,4)
    topology = a.output/'topology.json'
    (a.output/'topology-original.json').write_bytes(a.topology.read_bytes())
    topology.write_text(json.dumps(raw,indent=2,allow_nan=False))
    load_topology(topology)  # Reject duplicate directed edges before experiments.
    probability_file = None
    if a.probability_file:
        # C# CSV reader uses simple comma splitting; canonicalize validated CSV.
        g = load_topology(topology)
        m = PathModel(g)
        p = read_probabilities(m,a.probability_mode,filename=a.probability_file)
        require(all(not any(c in n for c in ',\r\n"') and n == n.strip() for n in g), 'Probability CSV requires simple unpadded node IDs')
        probability_file = a.output/'probabilities.csv'
        with probability_file.open('w',newline='') as f:
            w=csv.writer(f); w.writerow(['source','target','probability'])
            w.writerows((s,t,repr(float(p[i]))) for i,(s,t) in enumerate(m.edges))
    (a.output/'configuration.json').write_text(json.dumps(vars(a), default=str, indent=2))
    env = os.environ.copy()
    for key in ('RAHA_PATH_AUDIT','RAHA_WITNESS_PAIRS','RAHA_WITNESS_FILE','RAHA_RESULT_PATHS','RAHA_FAST_PRESOLVE'):
        env.pop(key,None)
    env['RAHA_KKT_MODE'] = a.kkt
    rows=[]
    configs = itertools.product(range(1,a.repeats+1),a.probability or [None],a.threshold or [None],a.backup,a.max_failures)
    for index,(rep,p,t,backup,k) in enumerate(configs,1):
        name=f'case{index:03d}-r{rep}'
        start=time.perf_counter()
        PathModel.paths.cache_clear()
        row=dict(case=name,rep=rep,topology=a.topology.name,primary=a.primary,backup=backup,
                 mode=a.probability_mode,p=p,threshold=t,max_failures=k,nodes=None,edges=None,
                 all_demands=None,candidates=None,attempts=0,upper_bound=None,python_gap=None,
                 python_certificate=False,verified_gap=None,global_certificate=False,verified_healthy=None,
                 verified_failed=None,route_tie_mismatches=None,solver_status=None,solver_mip_gap=None,
                 preprocess_s=None,discovery_s=None,csharp_s=0.,verify_s=0.,total_s=None,status='error',detail='')
        try:
            g=load_topology(topology)
            model=PathModel(g,a.primary,backup)
            require(0<=a.clusters<=len(g),'Invalid discovery cluster count')
            clusters=spectral_clusters(g,a.clusters,a.seed) if a.clusters else dict.fromkeys(g,0)
            budget=ProbabilityBudget(read_probabilities(model,a.probability_mode,p,probability_file),t,a.probability_mode,None if k==-1 else k)
            all_pairs=a.candidate_scope=='all' or (a.candidate_scope=='auto' and len(g)<=50)
            row.update(nodes=len(g),edges=len(model.edges),all_demands=len(g)*(len(g)-1),upper_bound=budget.capacity_bound(model.cap),preprocess_s=time.perf_counter()-start)
            dstart=time.perf_counter()
            witness,pool=discover(model,budget,clusters,a.demand_cap_ratio,a.tries,a.seed,all_pairs)
            row['discovery_s']=time.perf_counter()-dstart
            if witness['status']=='infeasible':
                row['status']='infeasible_probability'
            else:
                h,u,gap,upper,cert=verify_witness(model,budget,witness['demands'],witness['failed'],a.demand_cap_ratio)
                row.update(python_gap=gap,python_certificate=cert,candidates=len(witness['demands']))
                (a.output/f'{name}-python.json').write_text(json.dumps(dict(
                    demands=[dict(source=s,target=d,value=float(v)*model.scale) for (s,d),v in witness['demands'].items()],
                    failed_edges=[model.edges[i] for i in witness['failed']],healthy=h,failed=u,degradation=gap,
                    upper_bound=upper,certificate=cert),indent=2))
                if upper==0:
                    row.update(status='zero_failure_budget',verified_gap=0.,global_certificate=True,candidates=0)
                elif a.discover_only:
                    row['status']='python_certified' if cert else 'python_lower_bound'
                else:
                    # Start with witness support, then expand without silently
                    # dropping earlier candidates. Never require global equality.
                    selected=sorted(witness['demands'])
                    if not selected:
                        selected=pool[:min(16,a.max_candidates)]
                    require(len(selected)<=a.max_candidates,'Witness exceeds --max-candidates; increase cap')
                    best=None
                    last_status='no_candidates'
                    for attempt in range(a.expansions+1):
                        if not selected:
                            break
                        row['attempts']+=1
                        stem=a.output/f'{name}-a{attempt+1}'
                        pairs=stem.with_suffix('.pairs.json'); result=stem.with_suffix('.result.json'); paths=stem.with_suffix('.paths.json')
                        pairs.write_text(json.dumps(selected))
                        env['RAHA_WITNESS_FILE']=str(pairs)
                        env['RAHA_RESULT_PATHS']=str(paths)
                        cmd=['dotnet','run','--project','MetaOptimize.Cli','-c','Release','--no-build','--',
                             '--problemType','FailureAnalysis','--solver','Gurobi','--useDefaultTopology','false',
                             '--topologyFile',str(topology),'--downscale','1','--paths',str(a.primary),'--numExtraPaths',str(backup),
                             '--demandub',str(a.demand_cap_ratio*model.scale),'--maxNumFailures',str(k),
                             '--uniformFailureProbability',str(p if p is not None else -1),
                             '--failureProbThreshold',str(t if a.probability_mode=='failure' else -1),
                             '--scenarioProbThreshold',str(t if a.probability_mode=='scenario' else -1),
                             '--innerencoding','KKT','--gurobithreads',str(a.threads),'--numProcesses',str(a.threads),
                             '--timeout',str(a.timeout),'--resultFile',str(result),'--verbose']
                        if probability_file:
                            cmd+=['--failureProbabilityFile',str(probability_file)]
                        cstart=time.perf_counter()
                        code=process(cmd,env,stem.with_suffix('.log'),a.wall_timeout)
                        row['csharp_s']+=time.perf_counter()-cstart
                        last_status='wall_timeout' if code is None else 'solver_error'
                        if code==0 and result.is_file() and paths.is_file():
                            vstart=time.perf_counter()
                            try:
                                r=json.loads(result.read_text())
                                verified=verify_solver(model,budget,r,json.loads(paths.read_text()),set(selected),a.demand_cap_ratio,k,p,probability_file)
                                verified.update(solver_status=r['finalSolverStatus'],solver_mip_gap=r['finalMipGap'],candidates=len(selected))
                                if best is None or verified['verified_gap']>best['verified_gap']:
                                    best=verified
                                last_status='verified_lower_bound'
                                if verified['global_certificate']:
                                    best=verified
                                    break
                            except Exception as exc:
                                last_status='verification_error'
                                row['detail']=f'{type(exc).__name__}: {exc}'
                            finally:
                                row['verify_s']+=time.perf_counter()-vstart
                        # A timeout/error is not fixed by making a model bigger.
                        if last_status in ('wall_timeout','solver_error') or attempt==a.expansions:
                            break
                        if len(pool)<=len(selected):
                            extra=(sorted((s,d) for s in g for d in g if s!=d) if all_pairs else local_pairs(model))
                            present=set(pool)
                            pool=pool+[pair for pair in extra if pair not in present]
                        present=set(selected)
                        limit=min(a.max_candidates,max(16,2*len(selected)))
                        expanded=selected+[pair for pair in pool if pair not in present][:limit-len(selected)]
                        if len(expanded)==len(selected):
                            break
                        selected=expanded
                    if best is not None:
                        row.update(best,status='certified' if best['global_certificate'] else 'verified_lower_bound')
                        if not best['global_certificate']:
                            row['detail']=(row['detail']+'; ' if row['detail'] else '')+f'last attempt: {last_status}'
                    else:
                        row['status']=last_status
        except Exception as exc:
            row.update(status='error',detail=f'{type(exc).__name__}: {exc}')
        row['total_s']=time.perf_counter()-start
        rows.append(row)
        with (a.output/'timings.csv').open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=list(row)); writer.writeheader(); writer.writerows(rows)
        print(f'{name}: {row["status"]} p={p} T={t} backup={backup} k={k} Python={row["python_gap"]} C#={row["verified_gap"]} upper={row["upper_bound"]} pairs={row["candidates"]} total={row["total_s"]:.3f}s {row["detail"]}',flush=True)
    print(f'Results: {a.output / "timings.csv"}')
    return int(any(r['status'] in ('error','solver_error','wall_timeout','verification_error','no_candidates') for r in rows))


if __name__=='__main__':
    sys.exit(main())
