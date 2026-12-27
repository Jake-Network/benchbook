def discount(cents, code):
    if code is None:
        return 0
    if code.upper() == "TEN":
        return -(-cents // 10)
    if code.upper() == "FIVER":
        return min(500, cents)
    raise ValueError(f"unknown code: {code}")
