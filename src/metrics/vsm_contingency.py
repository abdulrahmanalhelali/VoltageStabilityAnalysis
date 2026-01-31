# src/metrics/vsm_contingency.py
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import re

import numpy as np
import pandas as pd


_OUTSERV_CANDS = ["outserv", "e:outserv"]
_NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")


def _set_outserv(obj: Any, value: int) -> bool:
    for a in _OUTSERV_CANDS:
        try:
            if hasattr(obj, "SetAttribute"):
                obj.SetAttribute(a, int(value))
            else:
                setattr(obj, a, int(value))
            return True
        except Exception:
            continue
    return False


def _elmres_load(app, res):
    try:
        res.Load()
        return
    except Exception:
        pass
    try:
        if hasattr(app, "LoadResData"):
            app.LoadResData(res)
        else:
            app.ResLoadData(res)
    except Exception:
        pass


def _to_float(x) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", ".")
    m = _NUM_RE.findall(s)
    if not m:
        return None
    try:
        return float(m[-1])
    except Exception:
        return None


def _elmres_get(res, row: int, col: Optional[int] = None) -> Optional[float]:
    try:
        out = res.GetValue(row) if col is None else res.GetValue(row, col)
    except Exception:
        return None

    # common PF pattern: (err, val)
    if isinstance(out, (list, tuple)) and len(out) == 2:
        err, val = out
        try:
            if int(err) != 0:
                return None
        except Exception:
            pass
        return _to_float(val)

    return _to_float(out)


def _get_children_elmres(res) -> List[Any]:
    children = []
    try:
        children = res.GetContents("*.ElmRes") or []
    except Exception:
        pass
    if not children:
        try:
            children = res.GetContents("*.ElmRes", 1) or []
        except Exception:
            pass
    if not children:
        try:
            if str(res.GetClassName()).lower() == "elmres":
                children = [res]
        except Exception:
            pass
    return children


def _find_voltage_col(app, child, bus_obj, list_res_vars_fn=None) -> Optional[int]:
    # Try FindColumn first
    try:
        if hasattr(child, "FindColumn"):
            for var in ("m:u", "m:U"):
                idx = child.FindColumn(bus_obj, var)
                if isinstance(idx, int) and idx >= 0:
                    return idx
    except Exception:
        pass

    # Fallback: list_res_vars() helper
    if list_res_vars_fn is not None:
        try:
            for v, idx in (list_res_vars_fn(app, child, bus_obj) or []):
                if str(v).strip().lower() in ("m:u", "m:U".lower()):
                    return int(idx)
        except Exception:
            pass

    return None


def _bus_terms(app, bus_name_regex: str = r"(?i)^bus\s*\d+\b") -> List[Any]:
    terms = app.GetCalcRelevantObjects("*.ElmTerm") or []
    rx = re.compile(bus_name_regex)
    buses = [t for t in terms if rx.search(str(getattr(t, "loc_name", "") or "").strip())]
    buses.sort(key=lambda x: str(getattr(x, "loc_name", "")))
    return buses if buses else terms


def _clean_str(x) -> Optional[str]:
    if x is None:
        return None
    try:
        if pd.isna(x):
            return None
    except Exception:
        pass
    s = str(x).strip()
    return s if s else None


def _obj_name(obj) -> Optional[str]:
    if obj is None:
        return None
    return _clean_str(getattr(obj, "loc_name", None)) or _clean_str(getattr(obj, "cDisplayName", None))


def _apply_contingency(cont) -> Tuple[str, str, Any]:
    """
    Returns (name_only, kind, pf_object_or_none)

    IMPORTANT: name_only is what goes into df['Contingency'].
    This fixes your 'Gen: G1' to become 'G1'.
    """
    kind = ""
    obj = None
    name = None

    # dataclass-like (kind/name/obj)
    if hasattr(cont, "kind") and hasattr(cont, "obj"):
        kind = _clean_str(getattr(cont, "kind", None)) or ""
        obj = getattr(cont, "obj", None)
        name = _clean_str(getattr(cont, "name", None)) or _obj_name(obj)

    # PF object directly
    elif hasattr(cont, "GetClassName") or hasattr(cont, "loc_name"):
        obj = cont
        name = _obj_name(cont)

    # dict-like
    elif isinstance(cont, dict):
        kind = _clean_str(cont.get("kind")) or ""
        obj = cont.get("obj") or cont.get("element") or cont.get("target") or cont.get("pf_obj")
        name = _clean_str(cont.get("name")) or _obj_name(obj)

    # tuple/list
    elif isinstance(cont, (tuple, list)):
        if len(cont) >= 2:
            name = _clean_str(cont[0])
            obj = cont[1]
        elif len(cont) == 1:
            obj = cont[0]
            name = _obj_name(obj)

    name_only = name or kind or "Contingency"
    return name_only, (kind or ""), obj

def _normalize_contingency_name(name: Any) -> str:
    s = _clean_str(name) or ""
    s2 = s.strip()
    if not s2:
        return "Base Case"
    low = s2.lower()
    if low in {"base", "basecase", "base case", "base_case", "n-0", "n0", "none"}:
        return "Base Case"
    return s2


def _xaxis_to_power_and_loading(
    x_axis: np.ndarray,
    p0_mw: Optional[float],
) -> Tuple[np.ndarray, Optional[np.ndarray], str]:
    """
    Returns:
      power_mw: np.ndarray
      loading_pu: np.ndarray | None
      x_kind: 'kW' | 'MW' | 'pu'
    """
    x = x_axis.astype(float)
    x_max = np.nanmax(x)

    # Clear kW signature
    if np.isfinite(x_max) and x_max > 20000:
        p_mw = x / 1000.0
        loading = (p_mw / float(p0_mw)) if (p0_mw is not None and np.isfinite(p0_mw) and p0_mw != 0) else None
        return p_mw, loading, "kW"

    # Clear MW signature (medium sized, not pu)
    if np.isfinite(x_max) and x_max > 5.0:
        p_mw = x
        loading = (p_mw / float(p0_mw)) if (p0_mw is not None and np.isfinite(p0_mw) and p0_mw != 0) else None
        return p_mw, loading, "MW"

    # Ambiguous small axis: decide using p0 if available
    if p0_mw is not None and np.isfinite(p0_mw):
        # If axis is very close to p0 magnitude, treat as MW
        if p0_mw > 0 and np.isfinite(x_max) and abs(x_max - p0_mw) <= 0.25 * abs(p0_mw):
            p_mw = x
            loading = p_mw / float(p0_mw) if p0_mw != 0 else None
            return p_mw, loading, "MW"

        # Otherwise treat as pu loading factor and map to MW using p0
        p_mw = x * float(p0_mw)
        return p_mw, x.copy(), "pu"

    # No p0: fallback
    return x.copy(), x.copy(), "pu"


def run_vsm_all_contingencies(
    *,
    app,
    ldf,
    pv_cmd,
    contingencies: List[Any],
    get_result_file_from_cmd: Callable[..., Any],
    save_network_state_fn: Callable[..., Dict[str, Any]],
    restore_network_state_fn: Callable[..., None],
    log_fn: Callable[..., None],
    p0_mw: Optional[float],
    list_res_vars_fn=None,
    bus_name_regex: str = r"(?i)^bus\s*\d+\b",
    export_pv_curves: bool = True,
    include_base_case: bool = True,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """
    Runs PV under each contingency, computes VSM per Bus+Contingency, AND optionally exports PV points.

    Returns:
      vsm_df, pv_df
    """
    buses = _bus_terms(app, bus_name_regex=bus_name_regex)
    if not buses:
        raise RuntimeError("No buses found to compute VSM.")

    baseline = save_network_state_fn(app)

    vsm_rows: List[Dict[str, Any]] = []
    pv_rows: List[Dict[str, Any]] = []
    
    # Build the run list
    cont_list = list(contingencies)

    if include_base_case:
        # avoid duplicates if user already passed something that normalizes to Base Case
        has_base = False
        for c in cont_list:
            n, _, _ = _apply_contingency(c)
            if _normalize_contingency_name(n) == "Base Case":
                has_base = True
                break
        if not has_base:
            cont_list = [{"name": "Base Case", "kind": "base", "obj": None}] + cont_list
            
    for cont in cont_list:
        cont_name, cont_kind, cont_obj = _apply_contingency(cont)
        cont_name = _normalize_contingency_name(cont_name)

        # Reset baseline
        restore_network_state_fn(app, baseline)

        if cont_obj is not None:
            ok = _set_outserv(cont_obj, 1)
            if not ok:
                log_fn(app, f"[VSM] WARNING: could not set outserv for '{cont_name}'")

        # Load flow
        rc = ldf.Execute()
        if rc != 0:
            log_fn(app, f"[VSM] LDF failed for '{cont_name}' rc={rc}")
            for b in buses:
                vsm_rows.append({
                    "Bus": getattr(b, "loc_name", "Bus?"),
                    "Contingency": cont_name,
                    "VSM_abs_P": np.nan,
                    "P0": p0_mw,
                    "Pcr": np.nan,
                    "V0": np.nan,
                    "Vcr": np.nan,
                })
            continue

        # PV
        rc_pv = pv_cmd.Execute()
        if rc_pv != 0:
            log_fn(app, f"[VSM] PV failed for '{cont_name}' rc={rc_pv}")
            for b in buses:
                vsm_rows.append({
                    "Bus": getattr(b, "loc_name", "Bus?"),
                    "Contingency": cont_name,
                    "VSM_abs_P": np.nan,
                    "P0": p0_mw,
                    "Pcr": np.nan,
                    "V0": np.nan,
                    "Vcr": np.nan,
                })
            continue

        pv_res = get_result_file_from_cmd(pv_cmd) or getattr(pv_cmd, "results", None)
        if not pv_res:
            log_fn(app, f"[VSM] No PV result object for '{cont_name}'")
            continue

        children = _get_children_elmres(pv_res)
        if not children:
            log_fn(app, f"[VSM] No ElmRes children for '{cont_name}'")
            continue

        best: Dict[str, Dict[str, float]] = {}  # bus -> metrics

        for child in children:
            _elmres_load(app, child)
            n = child.GetNumberOfRows()
            if n <= 1:
                continue

            x_axis = np.array([_elmres_get(child, r, None) for r in range(n)], dtype=float)
            if np.all(~np.isfinite(x_axis)):
                continue

            p_mw, loading_pu, x_kind = _xaxis_to_power_and_loading(x_axis, p0_mw)

            for b in buses:
                bus_name = str(getattr(b, "loc_name", "Bus?")).strip()
                col = _find_voltage_col(app, child, b, list_res_vars_fn=list_res_vars_fn)
                if col is None:
                    continue

                v = np.array([_elmres_get(child, r, col) for r in range(n)], dtype=float)
                mask = np.isfinite(p_mw) & np.isfinite(v)
                if mask.sum() < 2:
                    continue

                pp = p_mw[mask]
                vv = v[mask]
                lp = loading_pu[mask] if (loading_pu is not None) else None

                # sort by power
                idx = np.argsort(pp)
                pp = pp[idx]
                vv = vv[idx]
                if lp is not None:
                    lp = lp[idx]

                # Export PV points (optional)
                if export_pv_curves:
                    # We want Step index from original rows. Reconstruct it:
                    orig_idx = np.where(mask)[0][idx]
                    for k, r in enumerate(orig_idx):
                        pv_rows.append({
                            "Bus": bus_name,
                            "Contingency": cont_name,
                            "Step": int(r),
                            "Power_MW": float(pp[k]),
                            **({"Loading_pu": float(lp[k])} if lp is not None and np.isfinite(lp[k]) else {}),
                            "Voltage_pu": float(vv[k]),
                        })

                # Collapse point: max P
                i_cr = int(np.nanargmax(pp))
                Pcr = float(pp[i_cr])
                Vcr = float(vv[i_cr])

                # Operating point reference
                if p0_mw is not None and np.isfinite(p0_mw):
                    P0 = float(p0_mw)

                    # interpolate V0 at P0
                    if P0 <= pp[0]:
                        V0 = float(vv[0])
                    elif P0 >= pp[-1]:
                        V0 = float(vv[-1])
                    else:
                        j = int(np.searchsorted(pp, P0, side="left"))
                        p1, p2 = float(pp[j - 1]), float(pp[j])
                        v1, v2 = float(vv[j - 1]), float(vv[j])
                        V0 = v2 if abs(p2 - p1) < 1e-12 else (v1 + (P0 - p1) * (v2 - v1) / (p2 - p1))
                else:
                    P0 = float(pp[0])
                    V0 = float(vv[0])

                VSM = float(Pcr - P0)

                prev = best.get(bus_name)
                if (prev is None) or (np.isfinite(Pcr) and (Pcr > prev.get("Pcr", -np.inf))):
                    best[bus_name] = {"VSM_abs_P": VSM, "P0": P0, "Pcr": Pcr, "V0": V0, "Vcr": Vcr}

        # emit rows for all buses
        for b in buses:
            bus_name = str(getattr(b, "loc_name", "Bus?")).strip()
            m = best.get(bus_name)
            if not m:
                vsm_rows.append({
                    "Bus": bus_name,
                    "Contingency": cont_name,
                    "VSM_abs_P": np.nan,
                    "P0": p0_mw,
                    "Pcr": np.nan,
                    "V0": np.nan,
                    "Vcr": np.nan,
                })
            else:
                vsm_rows.append({
                    "Bus": bus_name,
                    "Contingency": cont_name,
                    **m,
                })

    restore_network_state_fn(app, baseline)

    vsm_df = pd.DataFrame(vsm_rows)
    pv_df = pd.DataFrame(pv_rows)

    if not vsm_df.empty and "VSM_abs_P" in vsm_df.columns:
        vsm_df = vsm_df.sort_values(["VSM_abs_P", "Contingency", "Bus"], ascending=[True, True, True])

    if not pv_df.empty:
        sort_cols = [c for c in ["Contingency", "Bus", "Step"] if c in pv_df.columns]
        if sort_cols:
            pv_df = pv_df.sort_values(sort_cols, ascending=True)

    return vsm_df, pv_df


def postprocess_vsm_all(
    out_dir: str | Path,
    *,
    vsm_df: Optional[pd.DataFrame] = None,
    vsm_csv: Optional[str | Path] = None,
) -> Dict[str, Path]:
    """
    Creates/overwrites:
      - vsm_all_contingencies.csv  (sorted worst-first by VSM_abs_P)
      - vsm_worst_per_bus.csv
      - vsm_worst_per_contingency.csv

    DOES NOT create vsm_all_contingencies_sorted.csv anymore.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # canonical file name
    all_path = out_dir / "vsm_all_contingencies.csv"

    if vsm_df is None:
        if vsm_csv is None:
            vsm_csv = all_path
        vsm_df = pd.read_csv(vsm_csv)

    df = vsm_df.copy()

    for c in ["P0", "V0", "Pcr", "Vcr", "VSM_abs_P"]:
        if c in df.columns:
            df[c] = pd.to_numeric(df[c], errors="coerce")

    # Sort globally: WORST first (smallest VSM)
    df_sorted = df.sort_values(["VSM_abs_P", "Contingency", "Bus"], ascending=[True, True, True])

    # overwrite canonical file (this is your only "sorted" output now)
    df_sorted.to_csv(all_path, index=False)

    # worst per bus (min VSM)
    worst_bus = (
        df_sorted.dropna(subset=["VSM_abs_P"])
        .groupby("Bus", as_index=False)
        .first()
        .sort_values(["VSM_abs_P", "Bus"], ascending=[True, True])
    )
    worst_bus_path = out_dir / "vsm_worst_per_bus.csv"
    worst_bus.to_csv(worst_bus_path, index=False)

    # worst per contingency (min VSM)
    worst_cont = (
        df_sorted.dropna(subset=["VSM_abs_P"])
        .groupby("Contingency", as_index=False)
        .first()
        .sort_values(["VSM_abs_P", "Contingency"], ascending=[True, True])
    )
    worst_cont_path = out_dir / "vsm_worst_per_contingency.csv"
    worst_cont.to_csv(worst_cont_path, index=False)

    # keep key name "sorted" for backwards compatibility with your main.py logging
    return {
        "sorted": all_path,
        "worst_per_bus": worst_bus_path,
        "worst_per_contingency": worst_cont_path,
    }

