def compute_fvsi(Z, X, Vi, Qj):
    if Vi == 0 or X == 0:
        return None
    return (4 * (Z**2) * Qj) / ((Vi**2) * X)
