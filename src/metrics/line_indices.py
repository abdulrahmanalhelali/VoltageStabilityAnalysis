import math
from src.pf_api.extract import (
    get_terminals_of_line,
    get_line_rx_ohm_total,
    get_line_end_flows,
    get_system_sbase_mva,
    get_terminal_vbase_kv,
    ohm_to_pu,
    mw_to_pu,
    mvar_to_pu,
    abs_or_zero,
)

from src.metrics.fvsi import compute_fvsi
from src.metrics.lqp import compute_lqp
from src.metrics.nlsi import compute_nlsi

def compute_line_indices(app):
    """
    Runs on the CURRENT solved load-flow snapshot.
    Returns list of dict rows for CSV.
    """
    Sbase = get_system_sbase_mva(app)

    lines = app.GetCalcRelevantObjects("*.ElmLne")
    out = []

    for line in lines:
        # terminals
        t1, t2 = get_terminals_of_line(line)

        # base voltage for per-unit conversion: use sending end nominal V
        Vbase_kV = get_terminal_vbase_kv(t1)

        # R/X total in ohm -> p.u.
        R_ohm, X_ohm = get_line_rx_ohm_total(line)
        R = ohm_to_pu(R_ohm, Vbase_kV, Sbase)
        X = ohm_to_pu(X_ohm, Vbase_kV, Sbase)
        Z = math.sqrt(R*R + X*X)

        # voltages in pu
        Vi = t1.GetAttribute("m:u")
        Vj = t2.GetAttribute("m:u")
        Vi = float(Vi) if Vi is not None else 0.0
        Vj = float(Vj) if Vj is not None else 0.0

        # line end flows (MW/MVAr) -> pu
        P1_MW, Q1_MVAr, P2_MW, Q2_MVAr = get_line_end_flows(line)
        Pi = mw_to_pu(P1_MW, Sbase)
        Qi = mvar_to_pu(Q1_MVAr, Sbase)
        Pj = mw_to_pu(P2_MW, Sbase)
        Qj = mvar_to_pu(Q2_MVAr, Sbase)

        # Use magnitude for stability indices (common practice in screening)
        Pi_abs = abs_or_zero(Pi)
        Pj_abs = abs_or_zero(Pj)
        Qj_abs = abs_or_zero(Qj)

        fv = compute_fvsi(Z=Z, X=X, Vi=Vi, Qj=Qj_abs)
        lq = compute_lqp(X=X, Vi=Vi, Pi=Pi_abs, Qj=Qj_abs)
        nl = compute_nlsi(R=R, X=X, Vi=Vi, Pj=Pj_abs, Qj=Qj_abs)

        out.append({
            "line": line.loc_name,
            "from_bus": t1.loc_name,
            "to_bus": t2.loc_name,
            "Vi_pu": Vi,
            "Vj_pu": Vj,
            "Sbase_MVA": Sbase,
            "Vbase_kV_used": Vbase_kV,
            "R_pu": R,
            "X_pu": X,
            "Z_pu": Z,
            "P_from_pu": Pi,
            "Q_from_pu": Qi,
            "P_to_pu": Pj,
            "Q_to_pu": Qj,
            "FVSI": fv,
            "LQP": lq,
            "NLSI": nl,
        })

    return out
