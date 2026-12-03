# Raha reproduction guide

This checkout contains the Microsoft MetaOpt C# solver integration and the project’s Python discovery and verification code. Run commands from the repository root. Start with the [README quickstart](../README.md) for the pinned environment, an offline replay, and a one-case smoke test. The measured records are listed in the [evidence index](../results/README.md).

## Reproduce the primary experiments

Build the Release CLI once and create a fresh directory for the experiment batch. These commands run one repetition per configuration. They use four primary paths per demand, one backup, a demand cap of half the mean directed LAG capacity, sparse KKT, and zero clusters.

```bash
dotnet build MetaOptimize.Cli/MetaOptimize.Cli.csproj -c Release
mkdir -p runs
run_dir=$(mktemp -d runs/primary.XXXXXX)

python scripts/run_raha.py --topology Topologies/Cogentco.json \
  --primary 4 --backup 1 --clusters 0 --max-failures 1 2 4 \
  --probability-mode count --output "$run_dir/cogentco-count"

python scripts/run_raha.py --topology Topologies/Cogentco.json \
  --primary 4 --backup 1 --clusters 0 --max-failures -1 \
  --probability-mode scenario --probability 0.002 \
  --threshold 1e-4 1e-7 1e-12 1e-17 1e-31 \
  --output "$run_dir/cogentco-scenario"

for topology in Uninet2010 GtsCe Kdl; do
  python scripts/run_raha.py --topology "Topologies/$topology.json" \
    --primary 4 --backup 1 --clusters 0 --max-failures 1 2 4 \
    --probability-mode count --output "$run_dir/$topology-count"
done

python scripts/verify_raha_results.py "$run_dir"/*
```

Use `--discover-only` to exercise Python candidate discovery without Gurobi. Read `timings.csv` after each run. A successful process exit can include feasible lower bounds or analytical results. `certified` marks a C# witness that attained the global capacity bound. `verified_lower_bound` marks a verified witness below that bound. `python_certified` records a Python-only certificate. `zero_failure_budget` is an analytical zero and `infeasible_probability` means the model admits no failure scenario, including the empty set. Solver errors, timeouts, and verification failures have their own statuses. The offline replay command expects bundles made entirely of `certified` rows and recomputes the throughput values from the saved C# paths and demands.

A run records its configuration, original and capacity-rounded topology, candidate pairs, Python witnesses, actual ordered C# paths, result JSON, attempt logs, and timings. With a probability CSV, it also freezes a validated copy in the bundle. Uniform probabilities are recorded as scalars in the configuration and results. Total time includes topology reload, discovery, the C# process, verification, and intermediate output. It excludes initial Python startup and imports, compilation, initial snapshots, and final CSV writing. Timings in the evidence index are individual observations on the team’s WSL2 machine.

## Failure models

- `count` admits any set of at most the supplied number of failures. It uses no probability inputs. A cap of `-1` removes the explicit count limit.
- `scenario` applies the probability of the exact failure set under independent failures, `prod(p_e for failed e) * prod(1 - p_e for surviving e)`. This is the formulation in §5.1 of Raha. Supply a threshold and either explicit uniform values or a CSV with header `source,target,probability` and one row per directed LAG. [Raha, §5.1](https://www.sivak.dev/assets/pdf/sigcomm25_raha.pdf)
- `failure` applies only the first product, the probability that all selected links fail regardless of the others. The compatibility presets `--preset cogentco` and `--preset b4` use this mode with historical synthetic values.

The CogentCo scenario run uses synthetic `p = 0.002` and thresholds selected to allow up to 1, 2, 4, 6, and 11 failures. Table 4 reports thresholds 0.1 and 0.01 and uses eight clusters. The team did not recover the original probability assignments, exact cluster membership, or route tie ordering. Appendix D.2 describes using one link per LAG and sampling probabilities based on a production network for public-topology experiments. The 500-unit demand cap here follows the half-average-capacity convention. [Raha, Table 4 and Appendix D.2](https://www.sivak.dev/assets/pdf/sigcomm25_raha.pdf#page=18)

For a uniform failure probability over 486 LAGs, the probability of a particular singleton scenario is `p * (1 - p)^485`. Its maximum is about 0.000758 at `p = 1/486`, below either published threshold. A fixed heterogeneous vector also constrains simultaneous feasibility. For two exact scenarios that differ on `r` LAGs, their probability product is at most `4^(-r)`. With uniform capacities, degradation of 6 and 10.5 requires at least 6 and 11 failed LAGs, respectively. At each published threshold, a singleton and the corresponding larger set therefore could not both meet that threshold under one shared independent vector and these capacity assumptions. Recovering the actual per-case inputs and probability constraint would determine whether those assumptions apply to Table 4.

## How certification works

For a fixed failed set, take an optimal healthy routing and remove traffic on paths that traverse any failed LAG. The retained flows remain feasible on the failed network. The throughput lost is at most the sum of failed LAG capacities. Summing the largest capacities up to the greatest admissible failure count gives a global upper bound, possibly loose for heterogeneous capacities and probabilities.

Python searches for promising demands using disconnected routes and, when needed, congestion-aware cut packing. MetaOpt solves with those selected origin–destination pairs on the full graph and can expand the set within a configured limit. Python then solves independent healthy and failed throughput LPs using the exported C# routes. It checks the failure set, demand cap, path lengths, and degradation, and records equal-hop route ties. A feasible solution attaining the capacity bound certifies optimality under this model, even with a nonzero solver MIP gap. Discovery is heuristic. The pipeline reports a global certificate when this independent bound closes.

The bound assumes maximum total throughput, fixed demands across the two networks, continuous splittable flows, whole directed LAG failures, and continued eligibility of surviving primary paths. The runner accepts simple directed MetaOpt JSON graphs with positive finite capacities at four-decimal precision. It constrains probabilities to `[1e-10, 1 - 1e-10]` for parity with the C# logarithm clamp. Some all-pairs C# variables are still created before candidate filtering. See `python scripts/run_raha.py --help` for tuning options.

## Targeted C# tests and KKT benchmark

With a working Gurobi license, build the test project and run the targeted regression filter in both stationarity modes.

```bash
dotnet build MetaOptimize.Test/MetaOptimize.Test.csproj -c Release
filter='FullyQualifiedName~RahaValidationTests|FullyQualifiedName~KktOptimizationTestsGurobiSOS|FullyQualifiedName~FailureAnalysisGurobiTests'
for mode in dense sparse; do
  RAHA_KKT_MODE="$mode" dotnet test MetaOptimize.Test/MetaOptimize.Test.csproj \
    -c Release --no-build --filter "$filter"
done
```

To summarize the recorded KKT benchmark without modifying its CSV, run:

```bash
python scripts/summarize_raha_kkt.py results/benchmarks/kkt
```

The optional `bash scripts/run_raha_kkt_benchmarks.sh` creates a new output directory under `runs/` and runs both regression and construction benchmarks. The dense reference skips zero derivatives, as does the sparse implementation. The measured speedup isolates stationarity construction. The full clustered CogentCo baseline did not complete, so the end-to-end timings are absolute measurements without a baseline speedup.

The Python discovery and verification model originated in the team’s earlier CS 440 implementation, `raha-reproduction-completed`. The topology and C# implementation derive from MetaOpt. [MetaOpt attribution and license](../LICENSE)
