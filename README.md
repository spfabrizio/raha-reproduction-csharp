# Reproducing WAN Degradation in Raha

Sebastian Pacheco and Phillip Kobylinski, Northwestern University CS 440 Advanced Networking, Fall 2026.

We studied the maximum-throughput degradation results for CogentCo in Table 4 of Raha. Allowing up to one, two, and four simultaneous directed LAG failures without probability constraints, we attained the theoretical upper bounds of 1, 2, and 4 using only 2, 4, and 8 active demand pairs, respectively. These certified global optima numerically match the bounded-failure results reported in the paper. However, exact reproduction of the probability-constrained experiments remains unresolved because the original failure probability vector and cluster assignments are unavailable. [Raha, ACM SIGCOMM 2025](https://doi.org/10.1145/3718958.3754348)

## Quickstart

From the repository root, use [uv](https://docs.astral.sh/uv/), .NET SDK 8, and a Gurobi license compatible with the 11.0.3 package already referenced by the C# projects. Python 3.14.8 is pinned in `.python-version`.

```bash
uv python install 3.14.8
uv venv --python 3.14.8 --seed
source .venv/bin/activate
uv pip install --only-binary :all: -r requirements-raha.txt
uv pip check

python -m pytest -q tests/python
python scripts/verify_raha_results.py
```

The tests and saved-certificate replay above require Python only. For a fresh restricted C# solve, activate your Gurobi license, then run:

```bash
dotnet build MetaOptimize.Cli/MetaOptimize.Cli.csproj -c Release
mkdir -p runs
run_dir=$(mktemp -d runs/smoke.XXXXXX)
python scripts/run_raha.py --topology Topologies/Cogentco.json --clusters 0 \
  --max-failures 1 --probability-mode count --output "$run_dir"
python scripts/verify_raha_results.py "$run_dir"
```

- [Experiment commands, certification method, and limitations](docs/RAHA_REPRODUCTION.md)
- [Recorded results and evidence index](results/README.md)
- [Upstream MetaOpt guide](docs/METAOPT_UPSTREAM.md) and [Microsoft MIT license](LICENSE)
