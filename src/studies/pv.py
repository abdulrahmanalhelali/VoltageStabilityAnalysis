import fnmatch

from src.pf_api.scenarios import create_scenario, activate_scenario, delete_scenario
from src.pf_api.extract import by_name, get_attr

def select_loads(all_loads, selectors):
    """
    selectors can be:
      - "*"            -> all loads
      - exact name     -> "Load A"
      - wildcard       -> "Load *" or "Load*" (all loads starting with "Load")
    Returns a unique list (preserves order).
    """
    if not selectors:
        raise RuntimeError("No load selectors provided (load_names is empty).")

    # If any selector is "*" => select all loads
    if any(sel == "*" for sel in selectors):
        return list(all_loads)

    selected = []
    for sel in selectors:
        # exact match first
        exact = by_name(all_loads, sel)
        if exact:
            selected.append(exact)
            continue

        # wildcard match
        matches = [ld for ld in all_loads if fnmatch.fnmatch(ld.loc_name, sel)]
        if matches:
            selected.extend(matches)
            continue

        raise RuntimeError(f"Load selector '{sel}' matched nothing.")

    # remove duplicates while preserving order
    seen = set() # set() is because it can only store unique elements and provide O(1) lookups
    uniq = []
    for ld in selected:
        if ld in seen:
            continue
        seen.add(ld)
        uniq.append(ld)

    return uniq


def delete_existing_scenarios_by_prefix(app, prefix):
    """
    Defensive cleanup: delete any pre-existing scenarios with a name prefix.
    """
    scen_folder = app.GetProjectFolder("scen")
    existing = scen_folder.GetContents()
    for obj in existing:
        try:
            if obj.loc_name.startswith(prefix):
                try:
                    obj.Deactivate()
                except Exception:
                    pass
                obj.Delete()
        except Exception:
            pass


def pv_sweep(app, ldf, load_names, monitor_bus_name, factors):
    # Clean up old sweep scenario if it exists (prevents "(2)" naming)
    delete_existing_scenarios_by_prefix(app, prefix="PV_SWEEP")

    # --- get objects ---
    loads = app.GetCalcRelevantObjects("*.ElmLod") # get all loads
    buses = app.GetCalcRelevantObjects("*.ElmTerm") # get all buses

    # --- select loads (supports *, wildcard, exact) ---
    sel_loads = select_loads(loads, load_names)
    if not sel_loads:
        raise RuntimeError("No loads selected for PV sweep.")

    # --- select monitored bus ---
    bus = by_name(buses, monitor_bus_name)
    if not bus:
        raise RuntimeError(f"Bus not found: {monitor_bus_name}")

    # --- store base P/Q (from current state, before scenarios) ---
    base = []
    for ld in sel_loads:
        P0 = float(get_attr(ld, ["plini"]))
        Q0 = float(get_attr(ld, ["qlini"]))
        base.append((ld, P0, Q0)) # tuple unit, every load with its base P and Q has its own index in the array

    P0_total = sum(P0 for (_, P0, _) in base)
    Q0_total = sum(Q0 for (_, _, Q0) in base)

    results = []
    last_ok = None

    # --- Create ONE scenario and reuse it ---
    scen = create_scenario(app, "PV_SWEEP")
    activate_scenario(scen)

    try:
        for k in factors:
            # apply scaling INSIDE the scenario
            for (ld, P0, Q0) in base:
                ld.SetAttribute("plini", P0 * k)
                ld.SetAttribute("qlini", Q0 * k)

            rc = ldf.Execute()
            if rc != 0:
                results.append({"k": k, "ok": False, "rc": rc})
                break

            V = bus.GetAttribute("m:u")
            V = float(V) if V is not None else None

            P_total = P0_total * k
            Q_total = Q0_total * k
            
            app.PrintPlain(f"PV step: k={k:.4f}, V={V:.5f} pu, P={P_total:.2f} MW, rc={rc}")

            row = {"k": k, "ok": True, "rc": rc, "Vpu": V, "P_MW": P_total, "Q_MVAr": Q_total}
            results.append(row)
            last_ok = dict(row)

    finally:
        # Always cleanup scenario once
        try:
            scen.Deactivate()
        except Exception:
            pass
        delete_scenario(scen)

    return results, last_ok
