"""Check one implementation's answer, then time it: the evaluation command `benchbook exp run` runs.

    python bench.py sieve

The seed (BENCHBOOK_EXP_SEED, set by exp run) shuffles the input, so each seed is a separate measurement of the same
work. A wrong answer exits 1, which exp run records as a failed run: it never becomes a best value or evidence. The
last line is a JSON object whose "value" is the primary metric, here the median time in milliseconds.

To use your own evaluation, keep that contract: exit non-zero when the result is wrong, and print
{"value": <your metric>} last (other numbers in that object are recorded as metrics too).
"""
from __future__ import annotations

import json
import os
import random
import statistics
import sys
import time

from impls import IMPLS

N = 30_000
EXPECTED = 3245  # primes below 30,000
REPEAT = 5


def main(name: str) -> int:
    seed = int(os.environ.get("BENCHBOOK_EXP_SEED", "0"))
    nums = list(range(N))
    random.Random(seed).shuffle(nums)
    fn = IMPLS[name]
    got = fn(nums)
    if got != EXPECTED:
        print(f"wrong answer: {name} counted {got} primes below {N}, expected {EXPECTED}")
        return 1
    times = []
    for _ in range(REPEAT):
        t = time.perf_counter()
        fn(nums)
        times.append((time.perf_counter() - t) * 1000)
    print(f"{name}: {REPEAT} runs, median {statistics.median(times):.2f} ms")
    print(json.dumps({"value": round(statistics.median(times), 4), "best_ms": round(min(times), 4)}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
