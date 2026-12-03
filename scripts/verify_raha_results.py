#!/usr/bin/env python3
"""Independently replay C#-certified results from saved Raha bundles."""
import argparse
import csv
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from raha_python.core import PathModel, ProbabilityBudget, load_topology
from raha_python.pipeline import close, read_probabilities, require, verify_solver


def verify_bundle(directory):
    config = json.loads((directory / 'configuration.json').read_text())
    topology = load_topology(directory / 'topology.json')
    probability_file = directory / 'probabilities.csv' if config['probability_file'] else None
    with (directory / 'timings.csv').open(newline='') as file:
        rows = list(csv.DictReader(file))
    require(rows, 'No cases in timings.csv')
    for row in rows:
        case = row['case']
        try:
            verify_case(directory, config, topology, probability_file, row)
        except (KeyError, ValueError, OSError) as exc:
            raise ValueError(f'{case}: {exc}') from exc
    return len(rows)


def verify_case(directory, config, topology, probability_file, row):
    case = row['case']
    attempts = int(row['attempts'])
    require(re.fullmatch(r'case\d+-r\d+', case) and attempts > 0, 'Invalid solver case')
    require(row['status'] == 'certified' and row['global_certificate'] == 'True',
            'Expected a C#-certified case')
    # The runner stops on the first certified attempt.
    stem = directory / f'{case}-a{attempts}'
    pairs = {tuple(pair) for pair in json.loads(stem.with_suffix('.pairs.json').read_text())}
    paths = json.loads(stem.with_suffix('.paths.json').read_text())
    result = json.loads(stem.with_suffix('.result.json').read_text())

    primary, backup = int(row['primary']), int(row['backup'])
    mode, count = row['mode'], int(row['max_failures'])
    uniform = float(row['p']) if row['p'] else None
    threshold = float(row['threshold']) if row['threshold'] else None
    require(primary == config['primary'] and backup in config['backup']
            and mode == config['probability_mode'] and count in config['max_failures']
            and uniform in (config['probability'] or [None])
            and threshold in (config['threshold'] or [None]), 'Case settings disagree with configuration')
    require(len(pairs) == int(row['candidates']), 'Candidate count disagrees with timings.csv')

    model = PathModel(topology, primary, backup)
    probabilities = read_probabilities(model, mode, uniform, probability_file)
    budget = ProbabilityBudget(probabilities, threshold, mode, None if count == -1 else count)
    if probability_file is not None:
        original = Path(config['output']) / 'probabilities.csv'
        require(result['probabilityFile'] == str(original), 'Unexpected recorded probability file')
        result['probabilityFile'] = str(probability_file)
    verified = verify_solver(
        model, budget, result, paths, pairs, config['demand_cap_ratio'], count,
        uniform, probability_file,
    )
    require(verified['global_certificate'], 'Replayed case does not attain its capacity bound')
    for field in ('verified_gap', 'upper_bound', 'verified_healthy',
                  'verified_failed', 'route_tie_mismatches'):
        require(close(verified[field], float(row[field])), f'{field} disagrees with timings.csv')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundles', type=Path, nargs='*',
                        help='Saved output directories (default: the five primary bundles)')
    args = parser.parse_args()
    directories = args.bundles or sorted((ROOT / 'results/primary').glob('*/'))
    if not directories:
        parser.exit(1, 'No saved Raha bundles found.\n')
    total = 0
    for directory in directories:
        try:
            count = verify_bundle(directory)
        except (KeyError, ValueError, OSError) as exc:
            parser.exit(1, f'{directory}: {exc}\n')
        total += count
        print(f'{directory.name}: {count} certified cases replayed')
    print(f'PASS: {total} saved C# certificates verified.')


if __name__ == '__main__':
    main()
