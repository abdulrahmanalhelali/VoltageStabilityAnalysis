from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.pf_api.scenarios import create_scenario, activate_scenario, delete_scenario
from src.pf_api.extract import by_name


def get_vpu(bus):
    """
    Read per-unit voltage from ElmTerm after a successful load flow.
    Tries common PF attribute keys.
    """
    for key in ("m:u", "m:ul", "m:u1"):
        try:
            v = bus.GetAttribute(key)
            if v is not None:
                return float(v)
        except Exception:
            pass
    raise RuntimeError(
        "Voltage attribute not available on bus. Run load flow and ensure bus is calc-relevant.")


def _set_first_attr(obj, attr_names, value) -> None:
    last_err = None
    for a in attr_names:
        try:
            obj.SetAttribute(a, value)
            return
        except Exception as e:
            last_err = e
    raise RuntimeError(
        f"Could not set any of {attr_names} on {obj.loc_name}. Last error: {last_err}")


def _get_first_attr(obj, attr_names):
    last_err = None
    for a in attr_names:
        try:
            return obj.GetAttribute(a)
        except Exception as e:
            last_err = e
    raise RuntimeError(
        f"Could not read any of {attr_names} on {obj.loc_name}. Last error: {last_err}")


def _find_parent_for_new_load(app, bus):
    """
    Create the injector inside the NETWORK model (netdat), ideally in the same grid folder as the bus.
    Avoid Settings/Temp/Recycle Bin at all costs.
    """

    # Best: use the grid container of the terminal (cpGrid)
    try:
        grid = bus.GetAttribute("cpGrid")
        if grid:
            return grid
    except Exception:
        pass

    # Next: climb parents until we are under netdat and NOT in Settings/Temp
    try:
        netdat = app.GetProjectFolder("netdat")
    except Exception:
        netdat = None

    def _is_bad_folder(obj) -> bool:
        try:
            full = obj.GetFullName()  # sometimes available
            return any(s in full.lower() for s in ["settings", "temp", "recycle bin", "recyclebin"])
        except Exception:
            # fallback: name only
            n = getattr(obj, "loc_name", "") or ""
            n = n.lower()
            return any(s in n for s in ["settings", "temp", "recycle bin", "recyclebin"])

    # walk up from bus parent
    try:
        p = bus.GetParent()
        while p:
            if netdat:
                try:
                    # if p is inside netdat and not bad, accept
                    if (p == netdat or p.IsChildOf(netdat)) and not _is_bad_folder(p):
                        return p
                except Exception:
                    # if IsChildOf not available, just avoid bad folders
                    if not _is_bad_folder(p):
                        return p
            else:
                if not _is_bad_folder(p):
                    return p
            p = p.GetParent()
    except Exception:
        pass

    # Fallback: netdat itself (still better than Settings)
    if netdat:
        return netdat

    raise RuntimeError(
        "Could not find a suitable NETWORK folder (netdat/cpGrid) to create QV injector.")


def _find_elmnet_of_bus(bus):
    """
    Walk up the parent chain until we hit the ElmNet that contains this terminal.
    Creating loads inside ElmNet is safe and calc-relevant.
    """
    p = bus
    for _ in range(50):
        if p is None:
            break
        # Prefer class-name check if available
        try:
            if p.GetClassName() == "ElmNet":
                return p
        except Exception:
            pass

        # Fallback: string-based check
        try:
            fn = p.GetFullName()
            if ".ElmNet" in fn:
                # if current object is exactly the ElmNet object, it will end with ".ElmNet"
                if fn.strip().endswith(".ElmNet") or fn.split("\\")[-1].endswith(".ElmNet"):
                    return p
        except Exception:
            pass

        try:
            p = p.GetParent()
        except Exception:
            p = None

    raise RuntimeError(
        f"Could not find ElmNet parent for bus '{getattr(bus, 'loc_name', '?')}'.")


def _get_or_create_cubicle(bus, name_hint="QV_CUB"):
    """
    Return an existing StaCubic on the terminal, or create one.
    Many PF element connections (ElmLod, ElmSym, etc.) use a cubicle, not the terminal directly.
    """
    # Try to find an existing cubicle
    try:
        cubs = bus.GetContents("*.StaCubic")
        if cubs:
            return cubs[0]
    except Exception:
        pass

    # Create a cubicle under the terminal
    try:
        cub = bus.CreateObject("StaCubic", name_hint)
        if cub:
            return cub
    except Exception as e:
        raise RuntimeError(
            f"Failed to create StaCubic on bus '{bus.loc_name}': {e}")

    raise RuntimeError(f"No StaCubic found/created on bus '{bus.loc_name}'")


def _connect_elmlod_to_bus(inj, bus, name_hint="QV_CUB"):
    """
    Connect ElmLod to bus.
    Try direct terminal connection first; if it doesn't stick, connect via cubicle.
    """
    # 1) Try direct (some PF setups allow it)
    try:
        inj.SetAttribute("bus1", bus)
        cb = inj.GetAttribute("bus1")
        if cb:
            return
    except Exception:
        pass

    # 2) Use cubicle connection (most reliable)
    cub = _get_or_create_cubicle(bus, name_hint=name_hint)
    try:
        inj.SetAttribute("bus1", cub)
    except Exception as e:
        raise RuntimeError(
            f"Could not connect ElmLod '{inj.loc_name}' to cubicle '{cub.loc_name}': {e}")

    # Verify it stuck
    cb = None
    try:
        cb = inj.GetAttribute("bus1")
    except Exception:
        cb = None
    if not cb:
        raise RuntimeError(
            f"Connection failed: ElmLod '{inj.loc_name}' bus1 is still empty after cubicle connect.")


def _create_qv_injector_load(app, bus, name="QV_INJ_TMP"):
    """
    Create a temporary ElmLod connected to `bus`, used as a controllable Q injector.
    """
    elmnet = _find_elmnet_of_bus(bus)

    # delete leftovers with same name (calc-relevant only)
    try:
        old = by_name(app.GetCalcRelevantObjects("*.ElmLod"), name)
        if old:
            try:
                old.Delete()
            except Exception:
                pass
    except Exception:
        pass

    inj = elmnet.CreateObject("ElmLod", name)
    if not inj:
        raise RuntimeError("Failed to create ElmLod injector object.")

    # Show exactly where PF created it (this is the key debug)
    try:
        app.PrintPlain(f"Injector created at: {inj.GetFullName()}")
    except Exception:
        app.PrintPlain(f"Injector created: {inj.loc_name}")

    # HARD FAIL if it lands in Settings/Temp/RecycleBin
    try:
        full = inj.GetFullName().lower()
        if any(s in full for s in ["settings", "temp", "recycle bin", "recyclebin"]):
            inj.Delete()
            raise RuntimeError(
                f"Injector was created in a forbidden folder: {inj.GetFullName()}")
    except Exception:
        pass

    # Connect (robust): try terminal first, else via StaCubic
    try:
        _connect_elmlod_to_bus(inj, bus, name_hint=f"{name}_CUB")
    except Exception as e:
        try:
            inj.Delete()
        except Exception:
            pass
        raise RuntimeError(
            f"Could not connect injector '{name}' to bus '{bus.loc_name}': {e}")

    inj.SetAttribute("outserv", 0)
    inj.SetAttribute("plini", 0.0)
    inj.SetAttribute("qlini", 0.0)

    # Verify connection immediately (before scenario)
    try:
        cb = inj.GetAttribute("bus1")
        app.PrintPlain(f"Injector bus1 now: {cb.loc_name if cb else 'None'}")
    except Exception:
        pass

    return inj


def _find_contingency_object(app, element_name: str):
    """
    Try common element classes for N-1 outage.
    """
    patterns = [
        "*.ElmLne",  # lines
        "*.ElmTr2",  # 2-winding transformers
        "*.ElmTr3",  # 3-winding transformers
        "*.ElmCoup",  # couplers/breakers (depends on model)
        # generators (not typical as outage for QV margin, but allowed)
        "*.ElmSym",
    ]
    for pat in patterns:
        objs = app.GetCalcRelevantObjects(pat)
        obj = by_name(objs, element_name)
        if obj:
            return obj
    return None


def _any_q_limit_violated(app) -> bool:
    # simplest: inspect last output window messages is hard via API,
    # so check generator attributes directly
    for g in app.GetCalcRelevantObjects("*.ElmSym") or []:
        try:
            q = float(g.GetAttribute("m:Qsum"))  # or "m:Q" depending on model
            qmax = float(g.GetAttribute("qmax"))
            qmin = float(g.GetAttribute("qmin"))
            if q > qmax + 1e-6 or q < qmin - 1e-6:
                return True
        except Exception:
            # if attributes not available, ignore
            pass
    return False


def _run_q_step(app, ldf, inj_load, bus, q_inj_mvar: float) -> Tuple[int, Optional[float]]:
    """
    q_inj_mvar: + => inject VARs, - => absorb VARs (inductive demand)
    Our ElmLod uses qlini positive = absorption, negative = injection
    => qlini = -q_inj_mvar
    """
    inj_load.SetAttribute("qlini", -float(q_inj_mvar))
    rc = ldf.Execute()
    if rc != 0:
        return rc, None

    # NEW: treat Q-limit violation as failure
    if _any_q_limit_violated(app):
        return 999, None  # use a nonzero rc to trigger failure handling

    v = get_vpu(bus)
    return rc, v


def _coarse_to_failure(
    app,
    ldf,
    inj_load,
    bus,
    q_start: float,
    q_step: float,
    q_min: float,
) -> Tuple[List[Dict[str, Any]], Optional[float], Optional[float]]:
    """
    Sweep from q_start down to q_min (typically 0 -> negative),
    stop at first failure. Return:
      - rows
      - last_ok_q
      - first_fail_q
    """
    rows: List[Dict[str, Any]] = []
    last_ok_q: Optional[float] = None
    first_fail_q: Optional[float] = None

    q = q_start
    while q >= q_min - 1e-12:
        rc, v = _run_q_step(app, ldf, inj_load, bus, q)
        if rc != 0:
            rows.append({"Qinj_MVAr": q, "ok": False, "rc": rc, "Vpu": None})
            first_fail_q = q
            break

        rows.append({"Qinj_MVAr": q, "ok": True, "rc": rc, "Vpu": v})
        last_ok_q = q
        q += q_step  # q_step is negative (e.g., -5)
    return rows, last_ok_q, first_fail_q


def _binary_search_qcrit(
    app,
    ldf,
    inj_load,
    bus,
    q_ok: float,
    q_fail: float,
    tol_mvar: float = 0.1,
    max_iter: int = 40,
) -> float:
    """
    Find critical Q between q_ok (solvable) and q_fail (unsolvable).
    Assumes q_ok > q_fail (e.g., -100 > -120).
    """
    lo = float(q_fail)
    hi = float(q_ok)

    # keep last solvable
    best = hi

    for _ in range(max_iter):
        if abs(hi - lo) <= tol_mvar:
            break
        mid = 0.5 * (hi + lo)
        rc, _ = _run_q_step(app, ldf, inj_load, bus, mid)
        if rc == 0:
            best = mid
            hi = mid
        else:
            lo = mid

    return float(best)


def _assert_injector_connected_and_relevant(app, inj, bus) -> None:
    # 1) must appear in calc-relevant objects list
    try:
        lods = app.GetCalcRelevantObjects("*.ElmLod")
        if inj not in lods:
            raise RuntimeError(
                f"Injector '{inj.loc_name}' is not calc-relevant (not in GetCalcRelevantObjects('*.ElmLod')). "
                "It was likely created in a temp/settings folder instead of the network model."
            )
    except Exception:
        # If PF API doesn't support membership test well, at least try name lookup
        lods = app.GetCalcRelevantObjects("*.ElmLod")
        found = by_name(lods, inj.loc_name)
        if found is None:
            raise RuntimeError(
                f"Injector '{inj.loc_name}' is not calc-relevant (not found by name in calc-relevant loads). "
                "Likely created outside the network model."
            )

    # 2) must be connected to the target bus
    connected = inj.GetAttribute("bus1")
    if connected is None:
        raise RuntimeError(
            f"Injector '{inj.loc_name}' has no bus1 connection.")

    # If bus1 is a cubicle, resolve its terminal
    try:
        if connected.GetClassName() == "StaCubic":
            connected_term = connected.GetAttribute("cterm")
        else:
            connected_term = connected
    except Exception:
        connected_term = connected

    if connected_term is None or getattr(connected_term, "loc_name", None) != getattr(bus, "loc_name", None):
        raise RuntimeError(
            f"Injector '{inj.loc_name}' is not connected to '{bus.loc_name}' "
            f"(connected to '{getattr(connected_term, 'loc_name', connected_term)}')."
        )


def _delete_any_object_by_fullname_contains(app, substr: str, class_mask: str = "*.ElmLod") -> int:
    """Best-effort cleanup of garbage objects that may live in Settings/Temp/Recycle Bin."""
    cnt = 0
    try:
        objs = app.GetProjectFolder("setdat").GetContents(
            class_mask, 1)  # includes Settings subtree
    except Exception:
        objs = []
    for o in (objs or []):
        try:
            fn = o.GetFullName()
            if substr in fn:
                o.Delete()
                cnt += 1
        except Exception:
            pass
    return cnt


def qv_margin_single_case(
    app,
    ldf,
    bus_name: str,
    contingency_element_name: Optional[str] = None,
    q_start: float = 0.0,
    q_step: float = -5.0,
    q_min: float = -300.0,
    tol_mvar: float = 0.1,
    scenario_name: str = "QV_SWEEP",
) -> Tuple[List[Dict[str, Any]], float]:
    """
    Compute a QV curve at one bus and return:
      - rows: Qinj vs V
      - q_margin: positive MVAr (how much additional reactive absorption can be tolerated)

    Q-margin is derived from the Q–V curve limit (nose/solvability boundary).
    """
    # cleanup any trash injectors from Settings/Temp/Recycle Bin that pollute the run
    _delete_any_object_by_fullname_contains(
        app, f"\\QV_INJ_{scenario_name}.ElmLod")
    _delete_any_object_by_fullname_contains(
        app, "\\Settings\\Temp\\Recycle Bin\\QV_INJ_")

    try:
        old_sc = by_name(app.GetProjectFolder("scen").GetContents(
            "*.IntScenario", 1), scenario_name)
        if old_sc:
            delete_scenario(old_sc)
    except Exception:
        pass
    
    buses = app.GetCalcRelevantObjects("*.ElmTerm")
    bus = by_name(buses, bus_name)
    if not bus:
        raise RuntimeError(f"QV bus not found: {bus_name}")
    app.PrintPlain(
        f"QV bus resolved to: {bus.GetFullName() if hasattr(bus, 'GetFullName') else bus.loc_name}")
    # Ensure base LF is solvable before starting
    rc0 = ldf.Execute()
    if rc0 != 0:
        raise RuntimeError(
            f"Base load flow failed before QV sweep (rc={rc0}).")

    inj = None
    scen = None
    rows: List[Dict[str, Any]] = []
    try:
        # Create injector FIRST (must be a real network object, not scenario/temp)
        inj = _create_qv_injector_load(
            app, bus, name=f"QV_INJ_{scenario_name}")

        # Now create + activate scenario (scenario will store param changes of existing objects)
        scen = create_scenario(app, scenario_name)
        activate_scenario(scen)
        # --- IMPORTANT: after scenario activation, results are deleted -> run LF first ---
        rc_base_in_scen = ldf.Execute()
        if rc_base_in_scen != 0:
            raise RuntimeError(
                f"Base LF failed inside scenario '{scenario_name}' (rc={rc_base_in_scen}).")

        # --- sanity check: injector is connected + calc-relevant (voltage may be regulated and not move) ---
        _assert_injector_connected_and_relevant(app, inj, bus)

        # optional: run one test LF to ensure no errors with injector present
        inj.SetAttribute("qlini", 0.0)
        rc_test = ldf.Execute()
        if rc_test != 0:
            raise RuntimeError(
                f"Load flow failed with injector present at Q=0 (rc={rc_test}).")

        # Apply contingency inside scenario (optional)
        if contingency_element_name:
            cont = _find_contingency_object(app, contingency_element_name)
            if not cont:
                raise RuntimeError(
                    f"Contingency element not found: {contingency_element_name}")
            cont.SetAttribute("outserv", 1)

        # Coarse sweep to first failure
        rows, last_ok_q, first_fail_q = _coarse_to_failure(
            app, ldf, inj, bus, q_start=q_start, q_step=q_step, q_min=q_min
        )

        if last_ok_q is None:
            raise RuntimeError("QV sweep: no converged point even at start Q.")

        # If never failed in coarse range, we did NOT find the QV limit within [q_start .. q_min]
        if first_fail_q is None:
            # Option 1: return NaN so downstream can continue but you can detect it
            q_margin = float("nan")
            # (optional) add a flag inside rows for debugging
            rows.append({"Qinj_MVAr": None, "ok": None, "rc": None,
                        "Vpu": None, "note": f"No collapse down to q_min={q_min}"})
            return rows, q_margin

        # Otherwise refine the collapse point
        q_crit = _binary_search_qcrit(
            app, ldf, inj, bus,
            q_ok=float(last_ok_q),
            q_fail=float(first_fail_q),
            tol_mvar=tol_mvar
        )
        q_margin = abs(float(q_crit) - float(q_start))
        return rows, q_margin

    finally:
        # cleanup scenario
        if scen is not None:
            try:
                scen.Deactivate()
            except Exception:
                pass
            try:
                delete_scenario(scen)
            except Exception:
                pass
        # delete injector element after scenario is gone
        if inj is not None:
            try:
                inj.Delete()
            except Exception:
                pass


def qv_pre_post_and_vqvi(
    app,
    ldf,
    bus_name: str,
    contingency_element_name: str,
    q_start: float = 0.0,
    q_step: float = -5.0,
    q_min: float = -300.0,
    tol_mvar: float = 0.1,
):
    """
    Runs:
      - Pre-contingency QV (no outage)
      - Post-contingency QV (with outage)
    Returns: (pre_rows, pre_margin, post_rows, post_margin)
    """
    pre_rows, pre_margin = qv_margin_single_case(
        app,
        ldf,
        bus_name=bus_name,
        contingency_element_name=None,
        q_start=q_start,
        q_step=q_step,
        q_min=q_min,
        tol_mvar=tol_mvar,
        scenario_name="QV_PRE",
    )

    post_rows, post_margin = qv_margin_single_case(
        app,
        ldf,
        bus_name=bus_name,
        contingency_element_name=contingency_element_name,
        q_start=q_start,
        q_step=q_step,
        q_min=q_min,
        tol_mvar=tol_mvar,
        scenario_name="QV_POST",
    )

    return pre_rows, pre_margin, post_rows, post_margin
