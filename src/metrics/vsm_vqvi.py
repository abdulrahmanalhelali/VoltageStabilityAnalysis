

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple
import pandas as pd
import numpy as np
import re

_NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

def postprocess_vqvi_all(out_dir: str | Path) -> dict[str, Path]:
    out_dir = Path(out_dir)
    src = out_dir / "vqvi_all_contingencies.csv"
    if not src.exists():
        raise FileNotFoundError(f"Missing {src}")

    df = pd.read_csv(src)

    # Ensure numeric
    if "VQVI" in df.columns:
        df["VQVI"] = pd.to_numeric(df["VQVI"], errors="coerce")

    # Sort "worst first": smaller VQVI => worse (less reactive margin after contingency)
    sort_cols = [c for c in ["VQVI", "Bus", "Contingency"] if c in df.columns]
    df_sorted = df.sort_values(sort_cols, ascending=[True] * len(sort_cols))

    sorted_path = out_dir / "vqvi_all_contingencies_sorted.csv"
    df_sorted.to_csv(sorted_path, index=False)

    # Worst per bus
    worst_bus = None
    if "Bus" in df_sorted.columns and "VQVI" in df_sorted.columns:
        worst_bus = (
            df_sorted.dropna(subset=["Bus", "VQVI"])
            .sort_values(["Bus", "VQVI"], ascending=[True, True])
            .groupby("Bus", as_index=False)
            .head(1)
        )
        worst_bus_path = out_dir / "vqvi_worst_per_bus.csv"
        worst_bus.to_csv(worst_bus_path, index=False)
    else:
        worst_bus_path = None

    # Worst per contingency
    if "Contingency" in df_sorted.columns and "VQVI" in df_sorted.columns:
        worst_cont = (
            df_sorted.dropna(subset=["Contingency", "VQVI"])
            .sort_values(["Contingency", "VQVI"], ascending=[True, True])
            .groupby("Contingency", as_index=False)
            .head(1)
        )
        worst_cont_path = out_dir / "vqvi_worst_per_contingency.csv"
        worst_cont.to_csv(worst_cont_path, index=False)
    else:
        worst_cont_path = None

    return {
        "sorted": sorted_path,
        "worst_per_bus": worst_bus_path,
        "worst_per_contingency": worst_cont_path,
    }
    
def _normalize_scenario(df: pd.DataFrame) -> pd.DataFrame:
    if "Scenario" in df.columns:
        df["Scenario"] = df["Scenario"].astype(str).str.strip()
    return df

def _is_base(cont: str) -> bool:
    s = (cont or "").strip().lower()
    return s in {"base", "basecase", "base case", "base_case"}

def _q_margin_minQ(g: pd.DataFrame, v_col: str, q_col: str) -> Tuple[float, float, float, float]:
    """
    Assumes PF sign convention where the collapse side corresponds to more negative Q
    (common in many Q-V exports). If your PF sign is inverted, switch idxmin->idxmax.
    """
    g = g.dropna(subset=[v_col, q_col]).copy()
    if g.empty:
        raise ValueError("Empty QV group after cleaning")

    # Operating point: prefer Step==0, else max voltage
    if "Step" in g.columns and g["Step"].notna().any():
        g0 = g[g["Step"] == 0]
        op_idx = int(g0.index[0]) if not g0.empty else int(g.index[0])
    else:
        op_idx = int(g[v_col].idxmax())

    q_op = float(g.loc[op_idx, q_col])
    v_op = float(g.loc[op_idx, v_col])

    nose_idx = int(g[q_col].idxmin())
    q_nose = float(g.loc[nose_idx, q_col])
    v_nose = float(g.loc[nose_idx, v_col])

    q_margin = q_op - q_nose  # positive if nose is more negative
    return q_margin, q_op, q_nose, v_nose

def _parse_bus_and_case(s: str) -> Tuple[str, str]:
    """
    Best-effort parsing:
      - bus: "Bus 5" if present, else "(unknown_bus)"
      - case: rest of scenario string after removing bus token
    """
    s = (s or "").strip()
    m = re.search(r"\bBus\s*\d+\b", s, flags=re.IGNORECASE)
    if not m:
        return "(unknown_bus)", s or "(unknown_case)"
    bus = m.group(0)
    case = (s[: m.start()] + s[m.end() :]).strip(" -_|")
    return bus, (case if case else "Base case")


def _to_float(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    if not s:
        return None
    m = _NUM_RE.findall(s)
    if not m:
        return None
    try:
        return float(m[-1])
    except ValueError:
        return None

def _pick_existing_col(df: pd.DataFrame, candidates: List[str]) -> str:
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(f"None of {candidates} exist. Columns: {list(df.columns)}")


def compute_vsm_from_pv_csv(
    pv_csv: str | Path,
    p0_override_mw: float | None = None,
    p0_mw: float | None = None,   # backward-compatible alias
) -> pd.DataFrame:
    df = pd.read_csv(pv_csv)

    group_cols = ["Bus", "Contingency"] if {"Bus", "Contingency"}.issubset(df.columns) else ["Scenario"]

    # Decide which override to use
    if p0_override_mw is None:
        p0_override_mw = p0_mw

    v_col = "Voltage_pu" if "Voltage_pu" in df.columns else ("Voltage" if "Voltage" in df.columns else None)
    if v_col is None:
        raise ValueError("PV CSV missing Voltage column for VSM (Voltage_pu / Voltage).")

    # ---- X axis handling: Power_MW preferred, else Power, else derive from Loading_pu if possible ----
    x_col = None
    if "Power_MW" in df.columns:
        x_col = "Power_MW"
    elif "Power" in df.columns:
        x_col = "Power"

    # numeric voltage
    df[v_col] = pd.to_numeric(df[v_col], errors="coerce")

    # If no power column, try derive from Loading_pu using p0_override_mw
    if x_col is None:
        if "Loading_pu" not in df.columns:
            raise ValueError("PV CSV missing Power_MW/Power and Loading_pu, cannot compute VSM.")
        if p0_override_mw is None or not np.isfinite(p0_override_mw):
            raise ValueError("PV CSV has no Power_MW; provide p0_mw to derive Power from Loading_pu.")

        df["Loading_pu"] = pd.to_numeric(df["Loading_pu"], errors="coerce")

        # Derive Power_MW per group (handles common PF conventions)
        # - If Loading starts near ~1.0 -> treat as multiplier: P = Loading * P0
        # - If Loading starts near ~0.0 -> treat as lambda: P = (1+Loading) * P0
        df["Power_MW"] = np.nan
        for key, g in df.groupby(group_cols):
            g2 = g.dropna(subset=["Loading_pu"]).copy()
            if g2.empty:
                continue
            l = g2["Loading_pu"].to_numpy(dtype=float)

            # look at the early part of curve (operating point)
            head_n = max(1, min(len(l), 5))
            l0 = float(np.nanmedian(l[:head_n]))

            if 0.7 <= l0 <= 1.3:
                p = l * float(p0_override_mw)
            else:
                p = (1.0 + l) * float(p0_override_mw)

            df.loc[g2.index, "Power_MW"] = p

        x_col = "Power_MW"

    # numeric power
    df[x_col] = pd.to_numeric(df[x_col], errors="coerce")

    rows = []
    for key, g in df.groupby(group_cols):
        g = g.dropna(subset=[x_col, v_col]).copy()
        if g.empty:
            continue

        g = g.sort_values(x_col)
        x = g[x_col].to_numpy(dtype=float)
        v = g[v_col].to_numpy(dtype=float)

        idxcr = int(np.nanargmax(x))
        Pcr = float(x[idxcr])
        Vcr = float(v[idxcr])

        # Operating point P0
        if p0_override_mw is not None and np.isfinite(p0_override_mw):
            P0 = float(p0_override_mw)

            # interpolate V0 at P0 (clamp ends)
            if P0 <= x[0]:
                V0 = float(v[0])
            elif P0 >= x[-1]:
                V0 = float(v[-1])
            else:
                i = int(np.searchsorted(x, P0, side="left"))
                x1, x2 = float(x[i - 1]), float(x[i])
                v1, v2 = float(v[i - 1]), float(v[i])
                if abs(x2 - x1) < 1e-12:
                    V0 = float(v2)
                else:
                    t = (P0 - x1) / (x2 - x1)
                    V0 = v1 + t * (v2 - v1)
        else:
            P0 = float(x[0])
            V0 = float(v[0])

        VSM_abs_P = Pcr - P0
        
        out = {}
        if group_cols == ["Bus", "Contingency"]:
            out["Bus"], out["Contingency"] = key
        else:
            out["Scenario"] = key

        out.update({
            "VSM_abs_P": VSM_abs_P,
            "P0": P0,
            "Pcr": Pcr,
            "V0": V0,
            "Vcr": Vcr,
        })
            
        rows.append(out)

    outdf = pd.DataFrame(rows)
    if not outdf.empty:
        sort_cols = ["VSM_abs_P"] + (["Bus", "Contingency"] if "Bus" in outdf.columns else ["Scenario"])
        outdf = outdf.sort_values(sort_cols, ascending=True)
    return outdf





def _q_margin_from_qv_group(g: pd.DataFrame, v_col: str, q_col: str) -> Tuple[float, float, float, float]:
    """
    Reactive margin from Q–V curve:
      - pick operating point as the point with maximum voltage (usually the start)
      - pick nose as minimum Q (lowest point of curve, per WECC-style interpretation)
    If your PF sign convention is inverted, you may need to switch min(Q) -> max(Q).
    """
    g = g.dropna(subset=[v_col, q_col]).copy()
    if g.empty:
        raise ValueError("Empty QV group after cleaning")

    # "Operating" point: max voltage on the traced curve
    op_idx = int(g[v_col].idxmax())
    q_op = float(g.loc[op_idx, q_col])
    v_op = float(g.loc[op_idx, v_col])

    # "Nose": lowest Q point
    nose_idx = int(g[q_col].idxmin())
    q_nose = float(g.loc[nose_idx, q_col])
    v_nose = float(g.loc[nose_idx, v_col])

    q_margin = q_op - q_nose  # gives positive if q_nose is more negative than q_op
    return q_margin, q_op, q_nose, v_nose


def compute_vqvi_from_qv_csv(qv_csv: Path) -> pd.DataFrame:
    df = pd.read_csv(qv_csv)

    # Backward compatibility: old exports used "Scenario" instead of "Bus"
    if "Bus" not in df.columns and "Scenario" in df.columns:
        df = df.rename(columns={"Scenario": "Bus"})

    # If Scenario still exists alongside Bus, drop it to avoid accidental dependency
    if "Scenario" in df.columns and "Bus" in df.columns:
        df = df.drop(columns=["Scenario"])

    # Ensure Contingency exists
    if "Contingency" not in df.columns:
        df["Contingency"] = "Base Case"


    # Columns
    v_col = _pick_existing_col(df, ["Voltage_pu", "V_pu", "Vpu", "Voltage"])
    q_col = _pick_existing_col(df, ["Q_Mvar", "Q_MVAr", "Q", "Reactive_Mvar"])

    # Ensure Bus/Contingency exist; otherwise parse from Scenario
    if "Bus" not in df.columns or "Contingency" not in df.columns:
        if "Scenario" not in df.columns:
            raise KeyError("QV CSV must contain Bus+Contingency or at least Scenario.")
        # last-resort parse: 'Bus 5 Base Case'
        def _parse(s: str) -> Tuple[str, str]:
            s = (s or "").strip()
            m = re.search(r"(?i)\bBus\s*\d+\b", s)
            bus = m.group(0).strip() if m else "Bus?"
            cont = re.sub(r"(?i)\bBus\s*\d+\b", "", s).strip()
            cont = re.sub(r"\s{2,}", " ", cont).strip()
            return bus, ("Base Case" if _is_base(cont) else cont)
        parsed = df["Scenario"].astype(str).map(_parse)
        df["Bus"] = parsed.map(lambda t: t[0])
        df["Contingency"] = parsed.map(lambda t: t[1])

    df[v_col] = df[v_col].map(_to_float)
    df[q_col] = df[q_col].map(_to_float)
    if "Step" in df.columns:
        df["Step"] = df["Step"].map(_to_float)

    df = df.dropna(subset=["Bus", "Contingency", v_col, q_col])
    if df.empty:
        return pd.DataFrame(columns=["Bus","Contingency","Q_margin","Q_op","Q_nose","V_at_Q_nose"])

    # Compute Q-margin per Bus+Contingency
    margins: List[Dict[str, object]] = []
    for (bus, cont), g in df.groupby(["Bus", "Contingency"], dropna=False):
        q_margin, q_op, q_nose, v_nose = _q_margin_minQ(g, v_col, q_col)
        margins.append({
            "Bus": bus,
            "Contingency": "Base Case" if _is_base(cont) else cont,
            "Q_margin": q_margin,
            "Q_op": q_op,
            "Q_nose": q_nose,
            "V_at_Q_nose": v_nose,
        })

    mdf = pd.DataFrame(margins)

    # Base margins (pre)
    pre = mdf[mdf["Contingency"].astype(str).map(_is_base)].copy()
    if pre.empty:
        raise ValueError("No Base Case found in QV CSV (Contingency column).")

    pre_map = {str(r["Bus"]): float(r["Q_margin"]) for _, r in pre.iterrows()}

    # Post margins
    post = mdf[~mdf["Contingency"].astype(str).map(_is_base)].copy()
    if post.empty:
        # Graceful: nothing to compute
        return pd.DataFrame(columns=["Bus","Contingency","Q_margin_pre","Q_margin_post","VQVI"])

    rows = []
    for _, r in post.iterrows():
        bus = str(r["Bus"])
        q_pre = pre_map.get(bus)
        q_post = float(r["Q_margin"])
        vqvi = (q_post / q_pre) if (q_pre is not None and abs(q_pre) > 1e-12) else None
        rows.append({
            "Bus": bus,
            "Contingency": r["Contingency"],
            "Q_margin_pre": q_pre,
            "Q_margin_post": q_post,
            "VQVI": vqvi,
        })

    out = pd.DataFrame(rows, columns=["Bus","Contingency","Q_margin_pre","Q_margin_post","VQVI"])
    if out.empty:
        return out
    return out.sort_values(["VQVI","Bus"], ascending=[True, True])

