#!/usr/bin/env python3
"""Summarize the three measured repetitions and check matched model dimensions."""
import argparse
import csv
import re
import statistics
from collections import defaultdict
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('directory', type=Path, help='Directory containing both benchmark logs')
    ap.add_argument('--output', type=Path, help='Optional path for a new summary CSV')
    args = ap.parse_args()
    timings = defaultdict(list)
    dimensions = {}
    for mode in ('dense', 'sparse'):
        log = (args.directory / f'kkt-benchmark-{mode}.log').read_text()
        matches = re.findall(r'KKT_STATIONARITY mode=(\w+) vars=(\d+) leq=(\d+) eq=(\d+) ms=([\d.]+)', log)
        for actual, n, leq, eq, ms in matches:
            if actual != mode:
                raise ValueError('Unexpected KKT mode')
            if int(n) != 50:
                timings[mode, int(n)].append(float(ms))
        dimensions[mode] = re.findall(r'KKT_DIMENSIONS n=(\d+) vars=(\d+) rows=(\d+) sos=(\d+)', log)
        if len(dimensions[mode]) != 10:
            raise ValueError(f'{mode}: expected ten model dimension records')
    if dimensions['dense'] != dimensions['sparse']:
        raise ValueError('Dense/sparse model dimensions differ')
    rows = []
    for n in (250, 1000, 3000):
        d, s = timings['dense', n], timings['sparse', n]
        if len(d) != 3 or len(s) != 3 or min(s) <= 0:
            raise ValueError(f'Invalid timing repetitions for n={n}')
        dm, sm = statistics.median(d), statistics.median(s)
        rows.append(dict(inner_variables=n, dense_trial_1_ms=d[0], dense_trial_2_ms=d[1], dense_trial_3_ms=d[2], sparse_trial_1_ms=s[0], sparse_trial_2_ms=s[1], sparse_trial_3_ms=s[2], dense_median_ms=dm, sparse_median_ms=sm, speedup=dm/sm))
        print(f'{n:5d}: dense={dm:.3f} ms, sparse={sm:.3f} ms, speedup={dm/sm:.2f}x')
    if args.output is not None:
        with args.output.open('x', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    print('PASS: all ten dense/sparse model dimensions match.')


if __name__ == '__main__':
    main()
