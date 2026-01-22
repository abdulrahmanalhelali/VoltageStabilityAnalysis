def compute_lqp(X, Vi, Pi, Qj):
    if Vi == 0:
        return None
    return 4 * (X / (Vi**2)) * (Qj + ((Pi**2) * X / (Vi**2)))
