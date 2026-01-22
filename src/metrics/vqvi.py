def compute_vqvi(q_margin_pre: float, q_margin_post: float):
    """
    VQVI = Qmargin_post / Qmargin_pre  (bus-level)
    Returns None if pre margin is invalid.
    """
    if q_margin_pre is None:
        return None
    q_margin_pre = float(q_margin_pre)
    if q_margin_pre <= 0.0:
        return None
    return float(q_margin_post) / q_margin_pre
