# Recorded experiment evidence

## Primary C# cases

Each directory contains the run settings, both topology snapshots, full-precision timings, Python witnesses, selected pairs, C# result JSON, and the exported ranked routes. All 17 cases attained their capacity bounds and passed independent replay from the saved C# outputs. Each row is one trial on WSL2 Ubuntu 22.04.3 with an Intel i9-13905H, .NET 8, and Gurobi 11.0.3.

### Count-only

Values within each cell are ordered by failure cap 1, 2, and 4. Every topology attained normalized degradation 1, 2, and 4 using 2, 4, and 8 active pairs.

| Topology | Nodes | Directed LAGs | Possible pairs | Total seconds |
|---|---:|---:|---:|---|
| [CogentCo](primary/general-cogentco-count/timings.csv) | 197 | 486 | 38,612 | 3.973, 2.593, 2.511 |
| [Uninet2010](primary/general-Uninet2010-count/timings.csv) | 74 | 202 | 5,402 | 2.563, 2.873, 2.204 |
| [GtsCe](primary/general-GtsCe-count/timings.csv) | 149 | 386 | 22,052 | 2.603, 2.427, 3.139 |
| [Kdl](primary/general-Kdl-count/timings.csv) | 754 | 1,790 | 567,762 | 10.076, 10.609, 11.744 |

### CogentCo full-scenario

The [CogentCo scenario run](primary/general-cogentco-scenario/timings.csv) used synthetic uniform `p = 0.002` with no explicit count cap.

| Threshold | Normalized degradation | Active pairs | Total seconds |
|---|---:|---:|---:|
| 1e-4 | 1 | 2 | 3.286 |
| 1e-7 | 2 | 4 | 3.277 |
| 1e-12 | 4 | 8 | 3.227 |
| 1e-17 | 6 | 12 | 2.583 |
| 1e-31 | 11 | 22 | 2.699 |

## KKT construction benchmark

The [raw timing summary](benchmarks/kkt/kkt-summary.csv) records three measured repetitions per size. Median speedups for 250, 1,000, and 3,000 inner variables were 8.81×, 10.08×, and 29.95×. All ten model dimension records matched between dense and sparse mode, including the warmup. These measurements cover stationarity construction. [Dense log](benchmarks/kkt/kkt-benchmark-dense.log), [sparse log](benchmarks/kkt/kkt-benchmark-sparse.log)

## Full clustered CogentCo baseline

All three logs are from unfinished full-model attempts with eight clusters. Interpret the stages from the contents because the original filenames are misleading.

| Log | Recorded outcome |
|---|---|
| [`cogentco-k1-dense.log`](baseline/cogentco-k1-dense.log) | Ends before a solver run. Elapsed construction time was not captured in this file. |
| [`cogentco-k1.log`](baseline/cogentco-k1.log) | The first model had 2,351,543 variables. It hit the 60 s native time limit without an incumbent, then result extraction failed. |
| [`cogentco-k1-sparse-aggressive.log`](baseline/cogentco-k1-sparse-aggressive.log) | Shows roughly 450 s of presolve on the first model. It contains no completed baseline result. |

## Provenance and supplemental cases

Primary directories came from `results/general-*/` and retain their original basenames. The two workstation path fields in each published `configuration.json` use repository-relative references. Solver data and timings are byte-preserved. The benchmark and baseline logs retain their original names with license-related lines removed and local paths shortened. Raw logs, the original configuration files, baseline partition inputs, and earlier experiments are preserved in the team’s private checksummed archive. The verifier regression uses byte-preserved copies of `results/end-to-end/p0.6-T0.1-r1.json` and `results/paths-restricted.json`. [Python verifier fixtures](../tests/python/fixtures/)

Supplemental Abilene and ring_20 runs also attained normalized degradation 1, 2, and 4. The one-failure Abilene case took 62.964 seconds and reached the capacity bound after Gurobi returned an incumbent with a 50% MIP gap. Both one-failure cases had nonzero failed throughput. Their full records are in the private archive.
