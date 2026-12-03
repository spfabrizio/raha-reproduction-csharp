#!/usr/bin/env bash
# Build and verify both KKT implementations, then collect construction timings.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $# -gt 0 ]]; then
    output="$1"
    mkdir -p -- "$(dirname -- "$output")"
    mkdir -- "$output"
else
    mkdir -p runs
    output="$(mktemp -d runs/kkt.XXXXXX)"
fi
unset RAHA_FAST_PRESOLVE RAHA_WITNESS_PAIRS RAHA_PATH_AUDIT RAHA_WITNESS_FILE RAHA_RESULT_PATHS
filter='FullyQualifiedName~RahaValidationTests|FullyQualifiedName~KktOptimizationTestsGurobiSOS|FullyQualifiedName~FailureAnalysisGurobiTests'
dotnet build MetaOptimize.Test/MetaOptimize.Test.csproj -c Release
for mode in dense sparse; do
    RAHA_KKT_MODE="$mode" dotnet test MetaOptimize.Test/MetaOptimize.Test.csproj \
        -c Release --no-build --filter "$filter" --logger 'console;verbosity=normal' \
        2>&1 | tee "$output/regression-$mode.log"
    RAHA_KKT_MODE="$mode" dotnet test MetaOptimize.Test/MetaOptimize.Test.csproj \
        -c Release --no-build --filter 'FullyQualifiedName~RahaKktBenchmarkTests' \
        --logger 'console;verbosity=detailed' 2>&1 | tee "$output/kkt-benchmark-$mode.log"
done
python scripts/summarize_raha_kkt.py "$output" --output "$output/kkt-summary.csv"
printf 'Results saved in %s\n' "$output"
