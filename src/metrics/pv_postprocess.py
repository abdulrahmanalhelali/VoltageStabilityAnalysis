from __future__ import annotations

from pathlib import Path
import re
import pandas as pd


_NUM_RE = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

def _to_float(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(",", ".")
    if not s:
        return None
    m = _NUM_RE.findall(s)
    return float(m[-1]) if m else None


def _pick_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    # returns the first matching column name (case-insensitive)
    low = {c.lower(): c for c in df.columns}
    for cand in candidates:
        if cand.lower() in low:
            return low[cand.lower()]
    return None


def build_outputs(
    pv_df: pd.DataFrame,
    outdir: str | Path,
    vmin_pu: float = 0.90,
    float_fmt: str = "%.6f",
) -> dict[str, pd.DataFrame]:
    """
    Generates:
      - pv_results_all_contingencies.csv
      - vsm_worst_per_contingency.csv
      - vsm_worst_per_bus.csv

    Expected minimum columns (any naming variant is OK):
      contingency, bus, lambda, v_pu
    Optional:
      p_total_mw, converged
    """
    outdir = Path(outdir)
    outdir.mkdir(parents=True, exist_ok=True)

    # --- normalize required columns ---
    c_cont = _pick_col(pv_df, ["contingency", "cont", "outage", "case"])
    c_bus  = _pick_col(pv_df, ["bus", "bus_id", "busname", "bus_name"])
    c_lam  = _pick_col(pv_df, ["lambda", "lam", "loading_factor", "load_factor"])
    c_v    = _pick_col(pv_df, ["v_pu", "vm_pu", "vm", "voltage", "voltage_pu"])
    c_p    = _pick_col(pv_df, ["p_total_mw", "p_total", "ptotal_mw", "p_mw", "p"])
    c_conv = _pick_col(pv_df, ["converged", "success", "ok"])

    missing = [name for name, col in [("contingency", c_cont), ("bus", c_bus), ("lambda", c_lam), ("v_pu", c_v)] if col is None]
    if missing:
        raise ValueError(
            "pv_df is missing required columns: "
            + ", ".join(missing)
            + ". Provide these (names can vary, but must exist)."
        )

    df = pv_df.copy()

    # rename to canonical
    df = df.rename(columns={c_cont: "contingency", c_bus: "bus", c_lam: "lambda", c_v: "v_pu"})
    if c_p:
        df = df.rename(columns={c_p: "p_total_mw"})
    if c_conv:
        df = df.rename(columns={c_conv: "converged"})

    # types
    df["contingency"] = df["contingency"].astype(str)
    df["bus"] = df["bus"].astype(str)
    df["lambda"] = df["lambda"].map(_to_float)
    df["v_pu"] = df["v_pu"].map(_to_float)
    if "p_total_mw" in df.columns:
        df["p_total_mw"] = df["p_total_mw"].map(_to_float)
    if "converged" in df.columns:
        # make sure converged is bool-like
        df["converged"] = df["converged"].astype(bool)
    else:
        df["converged"] = True  # assume all rows are converged if not provided

    # drop unusable rows
    df = df.dropna(subset=["lambda", "v_pu"])
    df = df.sort_values(["contingency", "bus", "lambda"], kind="mergesort")

    # add step index per (contingency,bus)
    df["step"] = df.groupby(["contingency", "bus"]).cumcount()

    # --- write full PV results ---
    pv_all_path = outdir / "pv_results_all_contingencies.csv"
    df.to_csv(pv_all_path, index=False, float_format=float_fmt)

    # --- compute system-level margin per contingency ---
    # system critical = max lambda among converged points in contingency (across all buses/rows)
    sys = (
        df[df["converged"]]
        .groupby("contingency", as_index=False)
        .agg(
                lambda_crit=("lambda", "max"),
            lambda_0=("lambda", "min"),
        )
    )
    sys["vsm_system_lambda"] = sys["lambda_crit"] - sys["lambda_0"]

    if "p_total_mw" in df.columns:
        # approximate P0 and Pcrit using rows closest to lambda_0 and lambda_crit in each contingency
        def _closest_p(sub: pd.DataFrame, target_lam: float) -> float | None:
            if sub.empty:
                return None
            sub2 = sub.dropna(subset=["p_total_mw"])
            if sub2.empty:
                return None
            idx = (sub2["lambda"] - target_lam).abs().idxmin()
            return float(sub2.loc[idx, "p_total_mw"])

        p0_list, pcrit_list = [], []
        for cont, sub in df[df["converged"]].groupby("contingency"):
            lam0 = float(sub["lambda"].min())
            lamc = float(sub["lambda"].max())
            p0_list.append((cont, _closest_p(sub, lam0)))
            pcrit_list.append((cont, _closest_p(sub, lamc)))

        p0 = pd.DataFrame(p0_list, columns=["contingency", "p0_mw"])
        pc = pd.DataFrame(pcrit_list, columns=["contingency", "pcrit_mw"])
        sys = sys.merge(p0, on="contingency", how="left").merge(pc, on="contingency", how="left")
        sys["vsm_system_p_mw"] = sys["pcrit_mw"] - sys["p0_mw"]

    # --- compute bus voltage-limit margin per (contingency,bus) ---
    def _bus_margin(sub: pd.DataFrame) -> pd.Series:
        sub = sub[sub["converged"]].sort_values("lambda")
        if sub.empty:
            return pd.Series(
                dict(lambda_0=None, lambda_limit=None, v_at_limit=None, hit_vmin=False, vsm_bus_lambda=None)
            )
        lam0 = float(sub["lambda"].iloc[0])

        # first lambda where V <= vmin_pu
        viol = sub[sub["v_pu"] <= vmin_pu]
        if not viol.empty:
            row = viol.iloc[0]
            lam_lim = float(row["lambda"])
            v_lim = float(row["v_pu"])
            hit = True
        else:
            # never violates vmin -> use last converged point (collapse proxy)
            row = sub.iloc[-1]
            lam_lim = float(row["lambda"])
            v_lim = float(row["v_pu"])
            hit = False

        out = dict(
            lambda_0=lam0,
            lambda_limit=lam_lim,
            v_at_limit=v_lim,
            hit_vmin=hit,
            vsm_bus_lambda=lam_lim - lam0,
        )

        if "p_total_mw" in sub.columns:
            # same “closest point” approach
            def _p_at(target_lam: float):
                sub2 = sub.dropna(subset=["p_total_mw"])
                if sub2.empty:
                    return None
                idx = (sub2["lambda"] - target_lam).abs().idxmin()
                return float(sub2.loc[idx, "p_total_mw"])

            p0 = _p_at(lam0)
            plim = _p_at(lam_lim)
            out["p0_mw"] = p0
            out["p_limit_mw"] = plim
            out["vsm_bus_p_mw"] = (plim - p0) if (p0 is not None and plim is not None) else None

        return pd.Series(out)

    bus = (
        df.groupby(["contingency", "bus"], as_index=False)
        .apply(_bus_margin, include_groups=False)
        .reset_index(drop=True)
    )

    # --- worst bus per contingency (min bus margin) ---
    # Use vsm_bus_lambda primarily; fall back to vsm_bus_p_mw if you prefer.
    tmp = bus.dropna(subset=["vsm_bus_lambda"]).copy()
    idx = tmp.groupby("contingency")["vsm_bus_lambda"].idxmin()
    worst_per_cont = tmp.loc[idx].merge(sys, on="contingency", how="left")

    worst_per_cont_path = outdir / "vsm_worst_per_contingency.csv"
    worst_per_cont.to_csv(worst_per_cont_path, index=False, float_format=float_fmt)

    # --- worst contingency per bus (min bus margin) ---
    idx2 = tmp.groupby("bus")["vsm_bus_lambda"].idxmin()
    worst_per_bus = tmp.loc[idx2].merge(sys, on="contingency", how="left")

    worst_per_bus_path = outdir / "vsm_worst_per_bus.csv"
    worst_per_bus.to_csv(worst_per_bus_path, index=False, float_format=float_fmt)

    return {
        "pv_all": df,
        "system": sys,
        "bus": bus,
        "vsm_worst_per_contingency": worst_per_cont,
        "vsm_worst_per_bus": worst_per_bus,
    }
