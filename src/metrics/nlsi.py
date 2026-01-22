def compute_nlsi(R, X, Vi, Pj, Qj):
    if Vi == 0:
        return None
    return 4 * (Pj * R + Qj * X) / (Vi**2)
