"""Offline results on a dataset: no audio, no credits.

Run with: .venv/bin/python run_dataset.py [dataset_dev.txt]

Reports, for every equation, whether the reader's outcome (OK / FLAGGED /
UNSUPPORTED) is the one the dataset expects and whether its spoken form is the
approved one, then lists equations that would sound identical to another.
"""
import sys
from collections import Counter, defaultdict

from dataset import load_dataset
from reader import read
from speech import expected_words


def main(path="dataset_dev.txt"):
    rows = load_dataset(path)
    outcome_ok, wording_ok, wording_total = 0, 0, 0
    spoken = {"B": defaultdict(list), "C": defaultdict(list)}
    by_expect = Counter()

    for row in rows:
        options = dict(functions=set(row["functions"]), variables=set(row["variables"]))
        readings = {style: read(row["latex"], style, **options) for style in "BC"}
        status = readings["C"].status
        by_expect[row["expect"]] += 1
        outcome_ok += status == row["expect"]
        line = f"{row['id']}  expect {row['expect']:<11} got {status:<11}"
        if status == "OK":
            for style, key in (("C", "spoken_c"), ("B", "spoken_b")):
                words = " ".join(expected_words(readings[style].tokens))
                spoken[style][words].append(row["id"])
                if row.get(key):
                    wording_total += 1
                    same = words == row[key]
                    wording_ok += same
                    if not same:
                        line += f"\n    {key} differs\n      file:   {row[key]}\n      reader: {words}"
        print(line)

    print(f"\n{len(rows)} equations: " + ", ".join(f"{n} {k}" for k, n in sorted(by_expect.items())))
    print(f"outcome as expected:       {outcome_ok}/{len(rows)}")
    print(f"spoken form as approved:   {wording_ok}/{wording_total}")
    for style, name in (("B", "plain speech"), ("C", "with cues")):
        clashes = [ids for ids in spoken[style].values() if len(ids) > 1]
        print(f"sound identical, {name}: {len(clashes)} groups {clashes}")


if __name__ == "__main__":
    main(*sys.argv[1:2])
