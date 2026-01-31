from __future__ import annotations
from pathlib import Path
from typing import Any, Callable, Tuple
import pandas as pd
from pandas.errors import EmptyDataError
import re
from src.metrics.line_indices import compute_line_indices


# ------------------ Column formatting (YOUR requested order) ------------------

_PREFERRED_ORDER = [
    "line",
    "Contingency",
    # indices
    "FVSI",
    "LQP",
    "NLSI",
    # powers
    "P_from_pu",
    "P_to_pu",
    "Q_from_pu",
    "Q_to_pu",
    # voltages
    "Vi_pu",
    "Vj_pu",
]

_DROP_COLS = {"from_bus", "to_bus", "line_name"}  # you asked to remove these

_LINE_PAIR_RE = re.compile(r"(\d+)\s*[-–—]\s*(\d+)")
_CIRCUIT_RE  = re.compile(r"\((\d+)\)")

def _line_sort_tuple(v: Any) -> tuple[int, int, int, str]:
    """
    Returns (i, j, circuit, fallback_str) where i<=j are the line endpoint bus numbers.
    Unknown formats are pushed to the end but still deterministic.
    """
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return (10**9, 10**9, 10**9, "")

    s = str(v).strip()
    m = _LINE_PAIR_RE.search(s)
    if not m:
        # push unknown formats to the end; sort lexicographically among them
        return (10**9, 10**9, 10**9, s.casefold())

    a = int(m.group(1))
    b = int(m.group(2))
    i, j = (a, b) if a <= b else (b, a)

    mc = _CIRCUIT_RE.search(s)
    circuit = int(mc.group(1)) if mc else 0

    return (i, j, circuit, s.casefold())


def sort_line_indices_by_contingency_then_line(df: pd.DataFrame) -> pd.DataFrame:
    """
    Sorts:
      1) Contingency (asc)
      2) line endpoints numeric (asc): 4-5, 4-6, 5-7, ...
      3) circuit if present (asc)
      4) fallback string (asc)
    """
    if df is None or df.empty:
        return df

    df = df.copy()

    # Ensure columns exist
    if "Contingency" not in df.columns:
        df["Contingency"] = "Base Case"

    if "line" not in df.columns:
        for alt in ("line_name", "Line", "LineName", "Name"):
            if alt in df.columns:
                df = df.rename(columns={alt: "line"})
                break

    if "line" not in df.columns:
        # nothing we can do; keep contingency sort only
        return df.sort_values(["Contingency"], ascending=[True], kind="mergesort")

    keys = df["line"].map(_line_sort_tuple)
    key_df = pd.DataFrame(
        keys.tolist(),
        columns=["__li_i", "__li_j", "__li_c", "__li_s"],
        index=df.index
    )
    df = pd.concat([df, key_df], axis=1)

    df = df.sort_values(
        ["Contingency", "__li_i", "__li_j", "__li_c", "__li_s"],
        ascending=[True, True, True, True, True],
        kind="mergesort",  # stable
    )

    return df.drop(columns=["__li_i", "__li_j", "__li_c", "__li_s"], errors="ignore")

def reorder_line_indices_df(df: pd.DataFrame) -> pd.DataFrame:
    """Drop redundant cols + reorder columns to your preferred layout."""
    if df is None or df.empty:
        # still enforce schema ordering if empty
        return pd.DataFrame(columns=_PREFERRED_ORDER)

    df = df.copy()

    # normalize line column
    if "line" not in df.columns:
        for alt in ("line_name", "Line", "LineName"):
            if alt in df.columns:
                df = df.rename(columns={alt: "line"})
                break

    # if we have both, drop line_name
    df = df.drop(columns=[c for c in df.columns if c in _DROP_COLS], errors="ignore")

    # reorder: preferred first, then whatever remains (in original order)
    first = [c for c in _PREFERRED_ORDER if c in df.columns]
    rest = [c for c in df.columns if c not in first]
    return df[first + rest]


def _cont_name(cont: Any) -> str:
    if isinstance(cont, dict):
        return str(cont.get("name", "Unnamed contingency"))
    return str(getattr(cont, "name", getattr(cont, "loc_name", "Unnamed contingency")))


def _cont_fields(cont: Any) -> Tuple[str, str, Any]:
    """Accepts Contingency dataclass or dict-like."""
    kind = getattr(cont, "kind", None) or (cont.get("kind") if isinstance(cont, dict) else "") or ""
    name = getattr(cont, "name", None) or (cont.get("name") if isinstance(cont, dict) else None) or str(cont)
    obj  = getattr(cont, "obj", None)  or (cont.get("obj")  if isinstance(cont, dict) else None)
    return str(kind), str(name), obj


def _set_outserv(obj: Any, out: bool) -> None:
    """Try both attribute names; different PF APIs expose either."""
    val = 1 if out else 0

    for attr in ("outserv", "e:outserv"):
        try:
            obj.SetAttribute(attr, val)
            return
        except Exception:
            pass

    # fallback: direct attribute
    try:
        setattr(obj, "outserv", val)
        return
    except Exception as e:
        raise RuntimeError(f"Cannot set out of service on {obj}: {e}")


def apply_contingency(cont: Any) -> None:
    _, _, obj = _cont_fields(cont)
    if obj is None:
        raise TypeError(f"Contingency has no 'obj': {cont}")
    _set_outserv(obj, True)


def clear_contingency(cont: Any) -> None:
    _, _, obj = _cont_fields(cont)
    if obj is None:
        return
    _set_outserv(obj, False)


def run_line_indices_all_contingencies(
    app,
    ldf,
    contingencies: list[Any],
    save_network_state_fn: Callable,
    restore_network_state_fn: Callable,
    log_fn: Callable,
) -> pd.DataFrame:
    """
    For each contingency:
      - restore base state
      - apply contingency (outserv=1)
      - run load flow
      - compute line indices on post-contingency solved state
    """
    base_state = save_network_state_fn(app)
    out_rows: list[dict[str, Any]] = []

    # ---- Base case
    restore_network_state_fn(app, base_state)
    rc0 = ldf.Execute()
    if rc0 == 0:
        base_rows = compute_line_indices(app) or []
        for r in base_rows:
            r["Contingency"] = "Base Case"
        out_rows.extend(base_rows)
    else:
        log_fn(app, f"[LineIdx] Base Case load flow failed rc={rc0}")

    # ---- Each contingency
    for k, cont in enumerate(contingencies, start=1):
        name = _cont_name(cont)
        log_fn(app, f"[LineIdx] ({k}/{len(contingencies)}) {name}")

        restore_network_state_fn(app, base_state)

        try:
            apply_contingency(cont)
            rc = ldf.Execute()
            if rc != 0:
                log_fn(app, f"[LineIdx] SKIP '{name}': load flow rc={rc}")
                continue

            rows = compute_line_indices(app) or []
            if not rows:
                log_fn(app, f"[LineIdx] WARNING '{name}': compute_line_indices returned 0 rows")

            for r in rows:
                r["Contingency"] = name
            out_rows.extend(rows)

        except Exception as e:
            log_fn(app, f"[LineIdx] SKIP '{name}': apply failed: {type(e).__name__}: {e}")
            continue
        finally:
            try:
                clear_contingency(cont)
            except Exception as e:
                log_fn(app, f"[LineIdx] WARNING '{name}': could not clear contingency: {type(e).__name__}: {e}")

        
    restore_network_state_fn(app, base_state)

    df = pd.DataFrame(out_rows) if out_rows else pd.DataFrame(
        columns=["line", "Contingency", "FVSI", "LQP", "NLSI", "P_from_pu", "P_to_pu", "Q_from_pu", "Q_to_pu", "Vi_pu", "Vj_pu"]
    )
    return reorder_line_indices_df(df)


def postprocess_line_indices_all(out_dir: str | Path) -> dict[str, Path]:
    out_dir = Path(out_dir)
    src = out_dir / "line_indices_all_contingencies.csv"
    if not src.exists():
        raise FileNotFoundError(f"Missing {src}")

    try:
        df = pd.read_csv(src)
    except EmptyDataError:
        df = pd.DataFrame(columns=["line", "Contingency", "FVSI", "LQP", "NLSI", "P_from_pu", "P_to_pu", "Q_from_pu", "Q_to_pu", "Vi_pu", "Vj_pu"])
        sorted_path = out_dir / "line_indices_all_contingencies_sorted.csv"
        df.to_csv(sorted_path, index=False)
        return {"sorted": sorted_path, "worst_per_contingency": None, "worst_per_line": None}

    # numeric for risk score
    idx_cols = [c for c in ["FVSI", "LQP", "NLSI"] if c in df.columns]
    if idx_cols:
        for c in idx_cols:
            df[c] = pd.to_numeric(df[c], errors="coerce")
        df["RiskScore"] = df[idx_cols].max(axis=1, skipna=True)
    else:
        df["RiskScore"] = pd.NA

    df_sorted = sort_line_indices_by_contingency_then_line(df)

    df_sorted = reorder_line_indices_df(df_sorted)
    sorted_path = out_dir / "line_indices_all_contingencies_sorted.csv"
    df_sorted.to_csv(sorted_path, index=False)

    # Worst per contingency
    worst_cont_path = None
    if "Contingency" in df_sorted.columns and "RiskScore" in df.columns:
        worst_cont = (
            df.dropna(subset=["Contingency", "RiskScore"])
            .sort_values(["Contingency", "RiskScore"], ascending=[True, False])
            .groupby("Contingency", as_index=False)
            .head(1)
        )
        worst_cont = reorder_line_indices_df(worst_cont)
        worst_cont_path = out_dir / "line_indices_worst_per_contingency.csv"
        worst_cont.to_csv(worst_cont_path, index=False)

    # Worst per line  ✅ FIXED: supports "line"
    worst_line_path = None
    line_col = "line" if "line" in df.columns else ("line_name" if "line_name" in df.columns else ("Line" if "Line" in df.columns else None))
    if line_col and "RiskScore" in df.columns:
        worst_line = (
            df.dropna(subset=[line_col, "RiskScore"])
            .sort_values([line_col, "RiskScore"], ascending=[True, False])
            .groupby(line_col, as_index=False)
            .head(1)
        )
        worst_line = reorder_line_indices_df(worst_line)
        worst_line_path = out_dir / "line_indices_worst_per_line.csv"
        worst_line.to_csv(worst_line_path, index=False)

    return {
        "sorted": sorted_path,
        "worst_per_contingency": worst_cont_path,
        "worst_per_line": worst_line_path,
    }
