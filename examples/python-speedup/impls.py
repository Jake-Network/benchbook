"""Three ways to count the primes in a list of numbers. Replace these with the code you want to speed up."""
from __future__ import annotations


def baseline(nums: list[int]) -> int:
    """Trial division of each number: the starting point."""
    count = 0
    for n in nums:
        if n < 2:
            continue
        i, prime = 2, True
        while i * i <= n:
            if n % i == 0:
                prime = False
                break
            i += 1
        count += prime
    return count


def sieve(nums: list[int]) -> int:
    """One sieve of Eratosthenes up to the largest number, then a lookup per number."""
    top = max(nums)
    is_prime = bytearray([1]) * (top + 1)
    is_prime[0:2] = b"\x00\x00"
    for i in range(2, int(top**0.5) + 1):
        if is_prime[i]:
            is_prime[i * i :: i] = bytearray(len(range(i * i, top + 1, i)))
    return sum(is_prime[n] for n in nums)


def early_exit(nums: list[int]) -> int:
    """Faster than the baseline, and wrong: `i * i < n` never tries the square root, so 4, 9, 25... count as prime."""
    count = 0
    for n in nums:
        if n < 2:
            continue
        i, prime = 2, True
        while i * i < n:
            if n % i == 0:
                prime = False
                break
            i += 1
        count += prime
    return count


IMPLS = {"baseline": baseline, "sieve": sieve, "early_exit": early_exit}
