def compute_vsm(P0, Pcr):
    if P0 == 0:
        return None
    v_abs = Pcr - P0
    v_pct = (v_abs / P0) * 100.0
    return v_abs, v_pct
