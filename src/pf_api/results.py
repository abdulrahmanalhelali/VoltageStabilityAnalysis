
def snapshot_result_objects(app):
    """
    Take a snapshot of potential result containers BEFORE/AFTER executing PV/QV.
    We'll diff them to see what PF created.
    """
    pats = ["*.ElmRes", "*.IntMat", "*.IntMon", "*.IntPrt"]
    out = []
    for pat in pats:
        try:
            objs = app.GetCalcRelevantObjects(pat) or []
        except Exception:
            objs = []
        for o in objs:
            try:
                out.append((o.GetClassName(), o.loc_name, o.GetFullName() if hasattr(o, "GetFullName") else o.loc_name))
            except Exception:
                out.append(("?", getattr(o, "loc_name", "?"), "?"))
    # stable sort for diffing
    out.sort(key=lambda x: (x[0], x[1], x[2]))
    return out

def diff_snapshots(before, after):
    b = set(before)
    a = set(after)
    created = sorted(list(a - b))
    removed = sorted(list(b - a))
    return created, removed
