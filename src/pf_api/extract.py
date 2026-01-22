import math

def get_attr(obj, names):
    last_err = None
    for n in names:
        try:
            return obj.GetAttribute(n)
        except Exception as e:
            last_err = e
    raise RuntimeError(f"None of these attributes exist on {obj}: {names}. Last error: {last_err}")

def try_attr(obj, names, default=None):
    for n in names:
        try:
            # returns first found attribute value that is true from names
            return obj.GetAttribute(n)
        except Exception:
            pass
    return default

def by_name(objs, loc_name):
    for o in objs:
        if getattr(o, "loc_name", None) == loc_name:
            return o
    return None

def safe_float(x, default=None):
    try:
        return float(x)
    except Exception:
        return default

def resolve_terminal(obj):
    """
    If obj is a cubicle-like object, try to resolve to its connected terminal.
    Otherwise return obj.
    """
    linked = try_attr(obj, ["cterm", "bus", "terminal", "tbus", "term"], default=None)
    return linked if linked else obj

def get_terminals_of_line(line):
    t1 = try_attr(line, ["bus1", "term1", "t1", "bushv", "bus_hv"])
    t2 = try_attr(line, ["bus2", "term2", "t2", "buslv", "bus_lv"])
    if not t1 or not t2:
        raise RuntimeError(f"Could not find terminals for line {line.loc_name}")

    # resolve cubicles to real terminals if needed
    t1 = resolve_terminal(t1)
    t2 = resolve_terminal(t2)

    return t1, t2


def get_line_length_km(line):
    # Common names for line length
    L = try_attr(line, ["dline", "length", "l", "len"], default=1.0)
    L = safe_float(L, 1.0)
    if L is None or L <= 0:
        L = 1.0
    return L

def get_line_rx_ohm_total(line):
    """
    Tries to obtain total R and X in ohms.
    PowerFactory often stores r/x per km + length.
    We'll attempt: (r_per_km, x_per_km)*length; if only total exists, length=1.
    """
    L = get_line_length_km(line)

    r = try_attr(line, ["r", "r1", "R1", "r_ohm_per_km"])
    x = try_attr(line, ["x", "x1", "X1", "x_ohm_per_km"])

    r = safe_float(r, None)
    x = safe_float(x, None)

    if r is None or x is None:
        # fallback: some models store total directly
        r_tot = safe_float(try_attr(line, ["R", "r_tot", "rline"]), None)
        x_tot = safe_float(try_attr(line, ["X", "x_tot", "xline"]), None)
        if r_tot is None or x_tot is None:
            raise RuntimeError(f"Could not read R/X for line {line.loc_name}")
        return r_tot, x_tot

    # heuristic: treat r/x as per-km, multiply by length
    return r * L, x * L

# gets system apparent power base in MVA
def get_system_sbase_mva(app):
    """
    Get system MVA base. Different PF models store it differently.
    We try a few likely places.
    """
    prj = app.GetActiveProject()
    sb = try_attr(prj, ["sbase", "Sbase", "sn", "Sn"], default=None)
    sb = safe_float(sb, None)
    if sb is not None and sb > 0:
        return sb

    # fallback: try network object (ElmNet)
    nets = app.GetCalcRelevantObjects("*.ElmNet")
    if nets:
        sb = try_attr(nets[0], ["sn", "snom", "Snom"], default=None)
        sb = safe_float(sb, None)
        if sb is not None and sb > 0:
            return sb

    # last resort
    return 100.0  # MVA (common default)

def zbase_ohm(Vbase_kV, Sbase_MVA):
    # Zbase = (V^2)/S, with V in kV, S in MVA -> ohms
    return (Vbase_kV**2) / Sbase_MVA

def get_terminal_vbase_kv(term):
    """
    Robust nominal voltage retrieval for terminals/cubicles.
    Tries:
      1) direct terminal attrs
      2) related busbar/terminal object
      3) voltage level / substation object
    """
    # 1) try direct on the object
    for attr in ["uknom", "Unom", "u_nom", "uk", "ukn"]:
        v = try_attr(term, [attr], default=None)
        v = safe_float(v, None)
        if v and v > 0:
            return v

    # 2) If this is a cubicle (Cub_*), try its connected terminal/busbar
    # Common references: 'cterm', 'bus', 'terminal', 'obj_id' varies by model
    linked = try_attr(term, ["cterm", "bus", "terminal", "tbus", "term"], default=None)
    if linked:
        for attr in ["uknom", "Unom", "u_nom", "uk", "ukn"]:
            v = try_attr(linked, [attr], default=None)
            v = safe_float(v, None)
            if v and v > 0:
                return v

    # 3) Try voltage level object (often StaCubic -> substation/voltage level)
    vl = try_attr(term, ["cpSubstat", "pSubstat", "fold_id", "cpGrid"], default=None)
    if vl:
        for attr in ["uknom", "Unom", "u_nom", "uk"]:
            v = try_attr(vl, [attr], default=None)
            v = safe_float(v, None)
            if v and v > 0:
                return v

    raise RuntimeError(f"Could not read nominal voltage for terminal {term.loc_name}")

def get_line_end_flows(line):
    """
    Returns (P1, Q1, P2, Q2) in MW/MVAr at the two ends.
    Attribute naming varies; we try common patterns.
    """
    P1 = try_attr(line, ["m:P:bus1", "m:P:term1", "m:P:1", "m:P:from", "m:P1", "m:P"])
    Q1 = try_attr(line, ["m:Q:bus1", "m:Q:term1", "m:Q:1", "m:Q:from", "m:Q1", "m:Q"])
    P2 = try_attr(line, ["m:P:bus2", "m:P:term2", "m:P:2", "m:P:to", "m:P2"], default=None)
    Q2 = try_attr(line, ["m:Q:bus2", "m:Q:term2", "m:Q:2", "m:Q:to", "m:Q2"], default=None)

    # If only one end available, mirror as fallback (not ideal, but avoids crashing)
    P1 = safe_float(P1, 0.0)
    Q1 = safe_float(Q1, 0.0)
    P2 = safe_float(P2, P1)
    Q2 = safe_float(Q2, Q1)

    return P1, Q1, P2, Q2

def mw_to_pu(P_MW, Sbase_MVA):
    return P_MW / Sbase_MVA

def mvar_to_pu(Q_MVAr, Sbase_MVA):
    return Q_MVAr / Sbase_MVA

def ohm_to_pu(Z_ohm, Vbase_kV, Sbase_MVA):
    return Z_ohm / zbase_ohm(Vbase_kV, Sbase_MVA)

def abs_or_zero(x):
    try:
        return abs(float(x))
    except Exception:
        return 0.0
