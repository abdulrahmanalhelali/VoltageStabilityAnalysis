from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple
import pandas as pd
import numpy as np
from src.pf_api.bus_filters import get_generator_bus_names, canonical_bus_name



_NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

def _to_float(x) -> Optional[float]:
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", ".")
    if not s:
        return None
    m = _NUM_RE.findall(s)
    return float(m[-1]) if m else None

def _elmres_get(res, row: int, col: Optional[int] = None) -> Optional[float]:
    """Robust ElmRes.GetValue() reader (supports (err,val) or val)."""
    try:
        out = res.GetValue(row) if col is None else res.GetValue(row, col)
    except Exception:
        return None

    if isinstance(out, (list, tuple)) and len(out) == 2:
        err, val = out
        try:
            if int(err) != 0:
                return None
        except Exception:
            pass
        return _to_float(val)

    return _to_float(out)

def _load_res(app, res) -> None:
    try:
        res.Load()
        return
    except Exception:
        pass
    if hasattr(app, "LoadResData"):
        app.LoadResData(res)
    else:
        app.ResLoadData(res)

def _get_elmres_children(res) -> List[Any]:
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

def set_outserv(obj, flag: int) -> None:
    """Set out of service for typical PF network elements."""
    try:
        obj.SetAttribute("outserv", int(flag))
        return
    except Exception:
        pass
    # some objects expose attribute directly
    try:
        obj.outserv = int(flag)
    except Exception as e:
        raise RuntimeError(f"Cannot set outserv on {getattr(obj, 'loc_name', obj)}: {e}")

@dataclass(frozen=True)
class Contingency:
    kind: str
    name: str
    obj: Any

def build_contingencies(app,
                       include_lines=True,
                       include_trafos=False,
                       include_gens=True,
                       include_shunts=False) -> List[Contingency]:
    conts: List[Contingency] = []

    if include_lines:
        for o in (app.GetCalcRelevantObjects("*.ElmLne") or []):
            if int(getattr(o, "outserv", 0)) == 0:
                conts.append(Contingency("Line", o.loc_name, o))

    if include_trafos:
        for cls in ("*.ElmTr2", "*.ElmTr3"):
            for o in (app.GetCalcRelevantObjects(cls) or []):
                if int(getattr(o, "outserv", 0)) == 0:
                    conts.append(Contingency("Trafo", o.loc_name, o))

    if include_gens:
        for cls in ("*.ElmSym", "*.ElmGenstat"):
            for o in (app.GetCalcRelevantObjects(cls) or []):
                if int(getattr(o, "outserv", 0)) == 0:
                    conts.append(Contingency("Gen", o.loc_name, o))

    if include_shunts:
        for cls in ("*.ElmShnt",):
            for o in (app.GetCalcRelevantObjects(cls) or []):
                if int(getattr(o, "outserv", 0)) == 0:
                    conts.append(Contingency("Shunt", o.loc_name, o))

    return conts

def export_qv_run(app, qv_cmd, get_result_file_from_cmd, contingency_label: str) -> pd.DataFrame:
    """
    Runs QV once (current network state) and returns rows:
      Bus, Contingency, Voltage_pu, Q_Mvar
    Assumes each ElmRes child corresponds to a bus QV curve (typical ComQvcurves output).
    """
    gen_bus_names = get_generator_bus_names(app, include_external_grids=True)
    rc = int(qv_cmd.Execute())
    if rc != 0:
        raise RuntimeError(f"QV Execute failed rc={rc}")

    qv_res = get_result_file_from_cmd(qv_cmd) or getattr(qv_cmd, "results", None)
    if not qv_res:
        raise RuntimeError("QV: no result object found from command")

    children = _get_elmres_children(qv_res)
    if not children:
        raise RuntimeError("QV: no ElmRes children in result object")

    rows: List[Dict[str, object]] = []
    for child in children:
        _load_res(app, child)
        n = int(child.GetNumberOfRows() or 0)
        if n <= 0:
            continue

        m = re.search(r"(?i)\bBus\s*\d+\b", getattr(child, "loc_name", "") or "")
        bus = (m.group(0).strip() if m else (getattr(child, "loc_name", "Bus?") or "Bus?"))
        bus = canonical_bus_name(bus)

        if bus in gen_bus_names:
            continue


        for r in range(n):
            v_pu = _elmres_get(child, r, None)  # x-axis
            q_mv = _elmres_get(child, r, 0)     # y-axis (only curve col)
            if v_pu is None or q_mv is None:
                continue
            rows.append({
                "Bus": bus,
                "Contingency": contingency_label,
                "Voltage_pu": v_pu,
                "Q_Mvar": q_mv,
            })

    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError("QV: exported 0 numeric points (check command bus selection / results)")
    return df

def q_margin_from_curve(curve: pd.DataFrame) -> Tuple[float, float, float, float]:
    """
    Returns (Q_margin, Q_op, Q_nose, V_at_nose)
    - op point: max Voltage
    - nose: min Q (common if Q becomes more negative at collapse)
    If your PF sign is inverted, flip to max Q.
    """
    g = curve.dropna(subset=["Voltage_pu", "Q_Mvar"]).copy()
    if g.empty:
        raise ValueError("Empty curve")

    op = g.loc[g["Voltage_pu"].idxmax()]
    q_op = float(op["Q_Mvar"])

    # choose nose as min Q by default
    nose = g.loc[g["Q_Mvar"].idxmin()]
    q_nose = float(nose["Q_Mvar"])
    v_nose = float(nose["Voltage_pu"])

    q_margin = q_op - q_nose
    # If margin is negative (weird sign convention), flip nose definition:
    if q_margin < 0:
        nose = g.loc[g["Q_Mvar"].idxmax()]
        q_nose = float(nose["Q_Mvar"])
        v_nose = float(nose["Voltage_pu"])
        q_margin = q_op - q_nose

    return q_margin, q_op, q_nose, v_nose

def compute_q_margins(df_qv: pd.DataFrame) -> pd.DataFrame:
    out = []
    for bus, g in df_qv.groupby("Bus"):
        qm, qop, qnose, vnose = q_margin_from_curve(g)
        out.append({
            "Bus": bus,
            "Q_margin": qm,
            "Q_op": qop,
            "Q_nose": qnose,
            "V_at_Q_nose": vnose,
        })
    return pd.DataFrame(out)

def run_vqvi_all_contingencies(app, ldf, qv_cmd, get_result_file_from_cmd,
                              contingencies: List[Contingency],
                              restore_network_state_fn,
                              save_network_state_fn,
                              log_fn,
                              max_failed: int = 50) -> pd.DataFrame:
    """
    Base QV once, then for each contingency apply outage -> LF -> QV -> compute VQVI per bus.
    Uses your save/restore to undo PV/QV scaling; also explicitly restores outserv on the tripped element.
    """
    # Save baseline (IMPORTANT: do this before running QV)
    baseline_state = save_network_state_fn(app)

    # Base LF + base QV
    rc = int(ldf.Execute())
    if rc != 0:
        raise RuntimeError(f"Base load flow failed rc={rc}")

    base_qv = export_qv_run(app, qv_cmd, get_result_file_from_cmd, contingency_label="Base Case")
    base_m = compute_q_margins(base_qv)
    pre_map = {str(r["Bus"]).strip(): float(r["Q_margin"]) for _, r in base_m.iterrows()}

    results = []
    failed = 0

    for k, c in enumerate(contingencies, 1):
        label = f"{c.name}"
        try:
            # restore EVERYTHING (loads, gens scaling, etc.)
            restore_network_state_fn(app, baseline_state)
            # apply outage
            set_outserv(c.obj, 1)

            # LF first (screen infeasible/islanding contingencies)
            rc = int(ldf.Execute())
            if rc != 0:
                raise RuntimeError(f"LF failed under contingency rc={rc}")

            post_qv = export_qv_run(app, qv_cmd, get_result_file_from_cmd, contingency_label=label)
            post_m = compute_q_margins(post_qv)

            for _, r in post_m.iterrows():
                bus = str(r["Bus"]).strip()
                q_pre = pre_map.get(bus)
                q_post = float(r["Q_margin"])
                vqvi = (q_post / q_pre) if (q_pre is not None and abs(q_pre) > 1e-12) else None
                results.append({
                    "Bus": bus,
                    "Contingency": label,
                    "Q_margin_pre": q_pre,
                    "Q_margin_post": q_post,
                    "VQVI": vqvi,
                    "V_at_Q_nose": float(r["V_at_Q_nose"]),
                    "Q_op_post": float(r["Q_op"]),
                    "Q_nose_post": float(r["Q_nose"]),
                })

            log_fn(app, f"[VQVI] {k}/{len(contingencies)} OK: {label}")

        except Exception as e:
            failed += 1
            log_fn(app, f"[VQVI] {k}/{len(contingencies)} FAILED: {label} -> {type(e).__name__}: {e}")
            if failed >= max_failed:
                log_fn(app, f"[VQVI] Too many failures ({failed}). Stopping early.")
                break
        finally:
            # ALWAYS clear the outage (in case your restore_state doesn't include lines)
            try:
                set_outserv(c.obj, 0)
            except Exception:
                pass
    
    # extra safety
    restore_network_state_fn(app, baseline_state)
    
    df = pd.DataFrame(results, columns=[
        "Bus", "Contingency", "Q_margin_pre", "Q_margin_post", "VQVI",
        "V_at_Q_nose", "Q_op_post", "Q_nose_post"
    ])
    return df.sort_values(["VQVI", "Bus"], ascending=[True, True], na_position="last")


def run_qv_all_contingencies(
    *,
    app,
    ldf,
    qv_cmd,
    contingencies,
    get_result_file_from_cmd,
    save_network_state_fn,
    restore_network_state_fn,
    log_fn,
    include_base_case: bool = True,
) -> pd.DataFrame:
    """
    Runs QV under each contingency and exports ALL QV curve points to a single DF.

    Output columns:
        Bus, Contingency, Step, Voltage_pu, Q_Mvar
    """

    # ---------- small helpers ----------
    def _set_outserv(obj, value: int) -> bool:
        if obj is None:
            return True
        for a in ("outserv", "e:outserv"):
            try:
                if hasattr(obj, "SetAttribute"):
                    obj.SetAttribute(a, int(value))
                else:
                    setattr(obj, a, int(value))
                return True
            except Exception:
                continue
        return False

    _NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

    def _to_float(x):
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

    def _elmres_load(res):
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

    def _elmres_get(res, row, col=None):
        try:
            out = res.GetValue(row) if col is None else res.GetValue(row, col)
        except Exception:
            return None
        if isinstance(out, (list, tuple)) and len(out) == 2:
            err, val = out
            try:
                if int(err) != 0:
                    return None
            except Exception:
                pass
            return _to_float(val)
        return _to_float(out)

    def _get_children_elmres(res):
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

    def _extract_bus(name: str) -> str:
        m = re.search(r"(?i)\bBus\s*\d+\b", str(name))
        return m.group(0).strip() if m else "Bus?"

    def _clean_cont_name(label: str) -> str:
        s = str(label).strip()
        # drop "Type: " prefix if present
        if ":" in s:
            s = s.split(":", 1)[1].strip()
        # normalize base name
        if s.lower() in {"base", "basecase", "base case", "base_case"}:
            return "Base Case"
        return s or "Contingency"

    def _apply_contingency(cont):
        # returns (label, obj)
        if cont is None:
            return "Base Case", None

        if hasattr(cont, "kind") and hasattr(cont, "obj"):
            name = getattr(cont, "name", None) or getattr(getattr(cont, "obj", None), "loc_name", None)
            kind = getattr(cont, "kind", None)
            label = f"{kind}: {name}" if (kind and name) else (name or kind or "Contingency")
            return label, getattr(cont, "obj", None)

        if isinstance(cont, dict):
            obj = cont.get("obj") or cont.get("element") or cont.get("target")
            kind = cont.get("kind")
            name = cont.get("name") or getattr(obj, "loc_name", None)
            label = f"{kind}: {name}" if (kind and name) else (name or kind or "Contingency")
            return label, obj

        if isinstance(cont, (tuple, list)) and len(cont) >= 2:
            return str(cont[0]), cont[1]

        # PF object directly
        return getattr(cont, "loc_name", None) or "Contingency", cont

    # ---------- run ----------
    baseline = save_network_state_fn(app)
    
    gen_bus_names = get_generator_bus_names(app, include_external_grids=True)

    cont_list = list(contingencies or [])
    if include_base_case:
        cont_list = [None] + cont_list

    rows = []

    for cont in cont_list:
        raw_label, cont_obj = _apply_contingency(cont)
        cont_name = _clean_cont_name(raw_label)

        restore_network_state_fn(app, baseline)

        if cont_obj is not None:
            ok = _set_outserv(cont_obj, 1)
            if not ok:
                log_fn(app, f"[QV-ALL] WARNING: could not set outserv for '{cont_name}'")

        rc = ldf.Execute()
        if rc != 0:
            log_fn(app, f"[QV-ALL] LDF failed for '{cont_name}' rc={rc}")
            continue

        rc_qv = qv_cmd.Execute()
        if rc_qv != 0:
            log_fn(app, f"[QV-ALL] QV failed for '{cont_name}' rc={rc_qv}")
            continue

        qv_res = get_result_file_from_cmd(qv_cmd) or getattr(qv_cmd, "results", None)
        if not qv_res:
            log_fn(app, f"[QV-ALL] No QV result object for '{cont_name}'")
            continue

        children = _get_children_elmres(qv_res)
        if not children:
            log_fn(app, f"[QV-ALL] No ElmRes children for '{cont_name}'")
            continue

        for child in children:
            _elmres_load(child)
            n = child.GetNumberOfRows()
            if n <= 0:
                continue

            bus_name = canonical_bus_name(_extract_bus(getattr(child, "loc_name", "")))
            if bus_name in gen_bus_names:
                continue


            for r in range(n):
                v_pu = _elmres_get(child, r, None)   # x-axis
                q_mv = _elmres_get(child, r, 0)      # y-axis
                if v_pu is None or q_mv is None:
                    continue

                rows.append({
                    "Bus": bus_name,
                    "Contingency": cont_name,
                    "Step": r,
                    "Q_Mvar": q_mv,
                    "Voltage_pu": v_pu,
                })

    restore_network_state_fn(app, baseline)

    df = pd.DataFrame(rows)
    if not df.empty:
        # Always sort by contingency
        df["Contingency"] = df["Contingency"].astype(str).str.strip()
        df["Bus"] = df["Bus"].astype(str).str.strip()
        df = df.sort_values(["Contingency", "Bus", "Step"], ascending=[True, True, True])
    return df

