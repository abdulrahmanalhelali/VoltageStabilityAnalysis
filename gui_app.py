"""
PowerFactory Voltage Stability Analysis - GUI Application

A comprehensive GUI for controlling voltage stability analyses, viewing results,
and generating plots from PowerFactory simulations.
"""

from fileinput import filename
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import os
import sys
import yaml
import csv
from pathlib import Path
import pandas as pd
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
from matplotlib.figure import Figure
from matplotlib.ticker import ScalarFormatter
import re
import numpy as np

# Add project root to path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))


class VSAnalysisGUI:
    def __init__(self, root):
        """
        Initialize the Voltage Stability Analysis GUI.
        
        Sets up all tabs (Configuration, Plots, Results & Metrics), loads configuration,
        and prepares the GUI for user interaction with PowerFactory analysis tools.
        
        Args:
            root: The Tkinter root window
        """
        self.root = root
        self.root.title("PowerFactory Voltage Stability Analysis")
        self.root.geometry("1200x800")

        self.current_toolbar = None
        self.current_plot_widget = None
        self.study_case_names = []

        # Defaults to avoid getattr() surprises
        self.pv_scenarios = ["(all)"]
        self.qv_scenarios = ["(all)"]

        # Load configuration
        self.config_path = PROJECT_ROOT / "config" / "case.yaml"
        self.config = self.load_config()

        # Create main notebook (tabbed interface)
        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=5, pady=5)
        
        self._csv_cache: dict[str, tuple[float, pd.DataFrame]] = {}

        # Create tabs (order matters: plots tab defines scenario widgets)
        # self.create_config_tab()
        self.create_metrics_tab()
        self.create_plots_tab()
        self.create_comparison_tab()

        # Status bar
        self.status_var = tk.StringVar(value="Ready")
        status_bar = ttk.Label(root, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)


    # -------------------- Startup Auto-load --------------------
    
    # --- CREATE METRICS TAB ---
    def create_metrics_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="📊 Results & Metrics")

        # Top-level categories
        cats = ttk.Notebook(tab)
        cats.pack(fill="both", expand=True)

        # ---------- PV & QV ----------
        pvqv_page = ttk.Frame(cats)
        cats.add(pvqv_page, text="PV & QV")

        pvqv_nb = ttk.Notebook(pvqv_page)
        pvqv_nb.pack(fill="both", expand=True)

        self._build_fixed_csv_view(pvqv_nb, "PV (Base)", "pv_results.csv")
        self._build_fixed_csv_view(pvqv_nb, "QV (Base)", "qv_results.csv")
        self._build_fixed_csv_view(pvqv_nb, "PV (All contingencies)", "pv_results_all_contingencies.csv")
        self._build_fixed_csv_view(pvqv_nb, "QV (All contingencies)", "qv_results_all_contingencies.csv")

        # ---------- VSM ----------
        vsm_page = ttk.Frame(cats)
        cats.add(vsm_page, text="VSM")

        vsm_nb = ttk.Notebook(vsm_page)
        vsm_nb.pack(fill="both", expand=True)

        self._build_fixed_csv_view(vsm_nb, "VSM (Base)", "vsm_results.csv")
        self._build_fixed_csv_view(vsm_nb, "VSM (All)", "vsm_all_contingencies.csv")
        self._build_fixed_csv_view(vsm_nb, "Worst Contingency per Bus", "vsm_worst_per_bus.csv")
        self._build_fixed_csv_view(vsm_nb, "Worst Bus per Contingency", "vsm_worst_per_contingency.csv")

        # ---------- VQVI ----------
        vqvi_page = ttk.Frame(cats)
        cats.add(vqvi_page, text="VQVI")

        vqvi_nb = ttk.Notebook(vqvi_page)
        vqvi_nb.pack(fill="both", expand=True)
        
        self._build_fixed_csv_view(vqvi_nb, "VQVI (All)", "vqvi_all_contingencies.csv")
        self._build_fixed_csv_view(vqvi_nb, "Worst Contingency per Bus", "vqvi_worst_per_bus.csv")
        self._build_fixed_csv_view(vqvi_nb, "Worst Bus per Contingency", "vqvi_worst_per_contingency.csv")

        # ---------- Line Indices ----------
        li_page = ttk.Frame(cats)
        cats.add(li_page, text="Line Indices")

        li_nb = ttk.Notebook(li_page)
        li_nb.pack(fill="both", expand=True)

        self._build_fixed_csv_view(li_nb, "Line Indices (Base)", "line_indices.csv")
        self._build_fixed_csv_view(li_nb, "Line Indices (All)", "line_indices_all_contingencies.csv")
        self._build_fixed_csv_view(li_nb, "Worst Contingency per Line", "line_indices_worst_per_line.csv")
        self._build_fixed_csv_view(li_nb, "Worst Line per Contingency", "line_indices_worst_per_contingency.csv")
        self._build_fixed_csv_view(li_nb, "PV End State", "line_indices_pv_end_state.csv")
        


    def _get_output_dir(self) -> str:
        """
        Get the configured output directory for analysis results.
        
        Returns the user-selected folder from GUI, or falls back to config file setting.
        
        Returns:
            str: Path to output directory
        """
        if hasattr(self, "output_folder_var"):
            v = (self.output_folder_var.get() or "").strip()
            if v:
                return v
        return self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")


    def _build_fixed_csv_view(self, notebook: ttk.Notebook, title: str, filename: str):
        page = ttk.Frame(notebook)
        notebook.add(page, text=title)

        top = ttk.Frame(page)
        top.pack(fill="x", padx=8, pady=6)

        path_label = ttk.Label(top, text="")
        path_label.pack(side="left")

        tree_frame = ttk.Frame(page)
        tree_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        tree = ttk.Treeview(tree_frame, show="headings")
        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        xsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        def load():
            path = Path(self._get_output_dir()) / filename
            path_label.config(text=str(path))
            self._load_csv_into_tree(str(path), tree)

        ttk.Button(top, text="Reload", command=load).pack(side="right")
        load()  # auto-load on tab creation

    def _load_csv_into_tree(self, csv_path: str, tree: ttk.Treeview):
        p = Path(csv_path)
        tree.delete(*tree.get_children())

        # Always show something in the table (no popups)
        if not p.exists():
            tree["columns"] = ["Status"]
            tree.heading("Status", text="Status")
            tree.column("Status", width=900, anchor="w")
            tree.insert("", "end", values=[f"Missing file: {p.name}"])
            return

        try:
            df = pd.read_csv(p)
        except Exception as e:
            tree["columns"] = ["Status"]
            tree.heading("Status", text="Status")
            tree.column("Status", width=900, anchor="w")
            tree.insert("", "end", values=[f"Failed to read CSV: {type(e).__name__}: {e}"])
            return

        if df.empty:
            tree["columns"] = ["Status"]
            tree.heading("Status", text="Status")
            tree.column("Status", width=900, anchor="w")
            tree.insert("", "end", values=[f"{p.name} is empty."])
            return

        cols = list(df.columns)
        tree["columns"] = cols
        for c in cols:
            tree.heading(c, text=c)
            tree.column(c, width=140, anchor="w")

        for row in df.itertuples(index=False):
            tree.insert("", "end", values=list(row))


    def _load_values_from_csv(self, filename: str, preferred_cols: list[str]) -> list[str]:
        out_dir = self._get_output_dir()
        path = Path(out_dir) / filename
        if not path.exists():
            return []

        df = pd.read_csv(path)

        for col in preferred_cols:
            if col in df.columns:
                vals = (
                    df[col]
                    .dropna()
                    .astype(str)
                    .map(lambda s: s.strip())
                    .unique()
                    .tolist()
                )
                return sorted([v for v in vals if v])

        return []


    # ==================== Comparison Tab (NEW) ====================

    def create_comparison_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="🧩 Comparison")

        # Controls (filter + reload + export)
        ctrl = ttk.Frame(tab)
        ctrl.pack(fill="x", padx=10, pady=8)

        ttk.Label(ctrl, text="Contingency filter:").pack(side="left", padx=(0, 6))
        self.compare_contingency_var = tk.StringVar(value="(all)")
        self.compare_contingency_combo = ttk.Combobox(
            ctrl, textvariable=self.compare_contingency_var, values=["(all)"], width=45, state="readonly"
        )
        self.compare_contingency_combo.pack(side="left")

        ttk.Label(ctrl, text="Max rows:").pack(side="left", padx=(16, 6))
        self.compare_max_rows_var = tk.IntVar(value=2000)
        ttk.Spinbox(ctrl, from_=100, to=200000, increment=100, textvariable=self.compare_max_rows_var, width=10).pack(side="left")

        ttk.Button(ctrl, text="Reload", command=self._reload_comparison_views).pack(side="right")
        ttk.Button(ctrl, text="Export current view…", command=self._export_current_comparison_view).pack(side="right", padx=(0, 8))

        # Sub-tabs
        self.compare_sub = ttk.Notebook(tab)
        self.compare_sub.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        self._compare_views = {}      # title -> {tree, label, compute_fn}
        self._compare_last_df = {}    # title -> df last computed (unfiltered or filtered)

        self._build_computed_view(self.compare_sub, "Contingency Summary", self._compute_contingency_summary_df)
        self._build_computed_view(self.compare_sub, "Bus Comparison (VSM + VQVI)", self._compute_bus_comparison_df)
        self._build_computed_view(self.compare_sub, "Line Comparison (Indices + RiskScore)", self._compute_line_comparison_df)

        # Reload when filter changes
        self.compare_contingency_var.trace_add("write", lambda *_: self._reload_comparison_views())

        # Initial populate
        self._update_compare_contingency_values()
        self._reload_comparison_views()

    def _build_computed_view(self, notebook: ttk.Notebook, title: str, compute_fn):
        page = ttk.Frame(notebook)
        notebook.add(page, text=title)

        top = ttk.Frame(page)
        top.pack(fill="x", padx=8, pady=6)

        path_label = ttk.Label(top, text="(computed)")
        path_label.pack(side="left")

        tree_frame = ttk.Frame(page)
        tree_frame.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        tree = ttk.Treeview(tree_frame, show="headings")
        ysb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        xsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ysb.set, xscrollcommand=xsb.set)

        tree.grid(row=0, column=0, sticky="nsew")
        ysb.grid(row=0, column=1, sticky="ns")
        xsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)

        ttk.Button(top, text="Reload this view", command=lambda: self._reload_one_comparison_view(title)).pack(side="right")

        self._compare_views[title] = {"tree": tree, "label": path_label, "compute_fn": compute_fn}

    # ---------- IO helpers ----------

    def _safe_read_csv(self, filename: str) -> pd.DataFrame | None:
        p = Path(self._get_output_dir()) / filename
        if not p.exists() or p.stat().st_size < 5:
            return None
        try:
            return pd.read_csv(p)
        except Exception:
            return None

    def _norm_cont(self, x) -> str:
        if pd.isna(x):
            return ""
        s = str(x).strip()
        if s.lower() in {"base", "basecase", "base case", "base_case"}:
            return "Base Case"
        return s

    def _pick_first_existing(self, df: pd.DataFrame, candidates: list[str]) -> str | None:
        for c in candidates:
            if c in df.columns:
                return c
        return None

    def _coerce_numeric(self, df: pd.DataFrame, cols: list[str]) -> None:
        for c in cols:
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")

    def _ensure_bus_cont(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        if "Bus" in df.columns:
            df["Bus"] = df["Bus"].astype(str).str.strip()
        if "Contingency" in df.columns:
            df["Contingency"] = df["Contingency"].map(self._norm_cont)
        else:
            df["Contingency"] = "Base Case"
        return df

    def _update_compare_contingency_values(self):
        # union of contingencies found in vsm/vqvi/line indices exports
        conts = set()

        vsm = self._load_vsm_for_compare()
        if vsm is not None and "Contingency" in vsm.columns:
            conts |= set(vsm["Contingency"].dropna().map(self._norm_cont).unique())

        vqvi = self._load_vqvi_for_compare()
        if vqvi is not None and "Contingency" in vqvi.columns:
            conts |= set(vqvi["Contingency"].dropna().map(self._norm_cont).unique())

        li = self._load_line_indices_for_compare()
        if li is not None and "Contingency" in li.columns:
            conts |= set(li["Contingency"].dropna().map(self._norm_cont).unique())

        conts = sorted([c for c in conts if c])
        vals = ["(all)"] + conts if conts else ["(all)"]

        self.compare_contingency_combo["values"] = vals
        if self.compare_contingency_var.get() not in vals:
            self.compare_contingency_var.set("(all)")

    # ---------- Load metric bundles ----------

    def _load_vsm_for_compare(self) -> pd.DataFrame | None:
        # prefer vsm_results.csv (your current output)
        for name in ["vsm_results.csv", "vsm_all_contingencies.csv"]:
            df = self._safe_read_csv(name)
            if df is not None and not df.empty:
                df = self._ensure_bus_cont(df)
                return df
        return None

    def _load_vqvi_for_compare(self) -> pd.DataFrame | None:
        # prefer raw all-contingencies; fallback to sorted
        for name in ["vqvi_all_contingencies.csv", "vqvi_results.csv"]:
            df = self._safe_read_csv(name)
            if df is not None and not df.empty:
                df = self._ensure_bus_cont(df)
                # ensure numeric
                self._coerce_numeric(df, ["VQVI", "Q_margin_pre", "Q_margin_post"])
                return df
        return None

    def _load_line_indices_for_compare(self) -> pd.DataFrame | None:
        # Combine base + stressed + all-contingencies if available
        frames = []

        base = self._safe_read_csv("line_indices.csv")
        if base is not None and not base.empty:
            if "Contingency" not in base.columns:
                base["Contingency"] = "Base Case"
            base["__source"] = "line_indices.csv"
            frames.append(base)

        stressed = self._safe_read_csv("line_indices_pv_end_state.csv")
        if stressed is not None and not stressed.empty:
            if "Contingency" not in stressed.columns:
                stressed["Contingency"] = "PV End State"
            stressed["__source"] = "line_indices_pv_end_state.csv"
            frames.append(stressed)

        allc = self._safe_read_csv("line_indices_all_contingencies.csv")
        if allc is not None and not allc.empty:
            if "Contingency" not in allc.columns:
                allc["Contingency"] = "Contingency?"
            allc["__source"] = "line_indices_all_contingencies.csv"
            frames.append(allc)

        if not frames:
            return None

        li = pd.concat(frames, ignore_index=True)
        li["Contingency"] = li["Contingency"].map(self._norm_cont)

        # Normalize line name column -> "line"
        if "line" not in li.columns:
            for cand in ["line_name", "Line", "LineName", "Name"]:
                if cand in li.columns:
                    li["line"] = li[cand].astype(str)
                    break
        if "line" in li.columns:
            li["line"] = li["line"].astype(str).str.strip()

        # Compute RiskScore (max of available indices) if missing
        idx_cols = [c for c in ["FVSI", "LQP", "NLSI"] if c in li.columns]
        self._coerce_numeric(li, idx_cols)
        if "RiskScore" not in li.columns:
            li["RiskScore"] = li[idx_cols].max(axis=1, skipna=True) if idx_cols else pd.NA

        return li

    # ---------- Table rendering ----------

    def _load_df_into_tree(self, df: pd.DataFrame, tree: ttk.Treeview, label: ttk.Label, title: str):
        # Apply contingency filter
        sel = (self.compare_contingency_var.get() or "(all)").strip()
        if sel != "(all)" and "Contingency" in df.columns:
            df = df[df["Contingency"].astype(str).map(self._norm_cont) == sel]

        # row limit for performance
        total = len(df)
        max_rows = max(100, int(self.compare_max_rows_var.get() or 2000))
        shown_df = df.head(max_rows).copy()

        # Update label
        label.config(text=f"{title}  |  rows shown: {len(shown_df)} / {total}  |  filter: {sel}")

        # Fill tree
        tree.delete(*tree.get_children())
        if shown_df.empty:
            tree["columns"] = ["Status"]
            tree.heading("Status", text="Status")
            tree.column("Status", width=900, anchor="w")
            tree.insert("", "end", values=["No rows after filtering."])
            return

        cols = list(shown_df.columns)
        tree["columns"] = cols
        for c in cols:
            tree.heading(c, text=c)
            tree.column(c, width=150, anchor="w")

        for row in shown_df.itertuples(index=False):
            tree.insert("", "end", values=list(row))

    def _reload_one_comparison_view(self, title: str):
        view = self._compare_views.get(title)
        if not view:
            return
        compute_fn = view["compute_fn"]
        tree = view["tree"]
        label = view["label"]

        try:
            df = compute_fn()
        except Exception as e:
            df = pd.DataFrame([{"Status": f"Failed to compute: {type(e).__name__}: {e}"}])

        self._compare_last_df[title] = df
        self._load_df_into_tree(df, tree, label, title)

    def _reload_comparison_views(self):
        # refresh contingency values (in case new files appeared)
        self._update_compare_contingency_values()

        for title in list(self._compare_views.keys()):
            self._reload_one_comparison_view(title)

    def _export_current_comparison_view(self):
        # export the currently selected sub-tab df (unlimited rows, but filtered)
        tab_id = self.compare_sub.select()
        title = self.compare_sub.tab(tab_id, "text")

        df = self._compare_last_df.get(title)
        if df is None or df.empty:
            messagebox.showwarning("Export", "Nothing to export in this view.")
            return

        # apply same filter as table (but export full, not limited)
        sel = (self.compare_contingency_var.get() or "(all)").strip()
        export_df = df
        if sel != "(all)" and "Contingency" in export_df.columns:
            export_df = export_df[export_df["Contingency"].astype(str).map(self._norm_cont) == sel].copy()

        default_name = re.sub(r"[^a-zA-Z0-9_]+", "_", title.strip()).strip("_").lower() + ".csv"
        out_dir = self._get_output_dir()

        path = filedialog.asksaveasfilename(
            title="Export CSV",
            defaultextension=".csv",
            initialdir=out_dir,
            initialfile=default_name,
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")]
        )
        if not path:
            return

        try:
            export_df.to_csv(path, index=False)
            self.status_var.set(f"Exported: {path}")
        except Exception as e:
            messagebox.showerror("Export Error", f"Failed to export:\n{type(e).__name__}: {e}")

    # ---------- Comparison computations ----------

    def _compute_contingency_summary_df(self) -> pd.DataFrame:
        vsm = self._load_vsm_for_compare()
        vqvi = self._load_vqvi_for_compare()
        li = self._load_line_indices_for_compare()

        conts = set()
        if vsm is not None and "Contingency" in vsm.columns:
            conts |= set(vsm["Contingency"].dropna().map(self._norm_cont).unique())
        if vqvi is not None and "Contingency" in vqvi.columns:
            conts |= set(vqvi["Contingency"].dropna().map(self._norm_cont).unique())
        if li is not None and "Contingency" in li.columns:
            conts |= set(li["Contingency"].dropna().map(self._norm_cont).unique())

        conts = sorted([c for c in conts if c])

        rows = []
        vsm_col = None
        if vsm is not None:
            vsm_col = self._pick_first_existing(vsm, ["VSM_abs_P", "VSM", "VSM_abs"])

        for cont in conts:
            rec = {"Contingency": cont}

            # worst VSM bus (smaller margin = worse)
            if vsm is not None and vsm_col and {"Bus", "Contingency", vsm_col}.issubset(vsm.columns):
                g = vsm[vsm["Contingency"].map(self._norm_cont) == cont].copy()
                self._coerce_numeric(g, [vsm_col])
                g = g.dropna(subset=[vsm_col])
                if not g.empty:
                    w = g.sort_values(vsm_col, ascending=True).iloc[0]
                    rec["WorstBus_VSM"] = w["Bus"]
                    rec["WorstVSM"] = float(w[vsm_col])

            # worst VQVI bus (smaller ratio = worse)
            if vqvi is not None and {"Bus", "Contingency", "VQVI"}.issubset(vqvi.columns):
                g = vqvi[vqvi["Contingency"].map(self._norm_cont) == cont].copy()
                self._coerce_numeric(g, ["VQVI"])
                g = g.dropna(subset=["VQVI"])
                if not g.empty:
                    w = g.sort_values("VQVI", ascending=True).iloc[0]
                    rec["WorstBus_VQVI"] = w["Bus"]
                    rec["WorstVQVI"] = float(w["VQVI"])

            # worst line by RiskScore (larger = worse)
            if li is not None and {"line", "Contingency", "RiskScore"}.issubset(li.columns):
                g = li[li["Contingency"].map(self._norm_cont) == cont].copy()
                self._coerce_numeric(g, ["RiskScore"])
                g = g.dropna(subset=["RiskScore"])
                if not g.empty:
                    w = g.sort_values("RiskScore", ascending=False).iloc[0]
                    rec["WorstLine"] = w["line"]
                    rec["WorstLineRisk"] = float(w["RiskScore"])

            rows.append(rec)

        if not rows:
            return pd.DataFrame([{"Status": "No contingencies found in metric files."}])
        return pd.DataFrame(rows)

    def _compute_bus_comparison_df(self) -> pd.DataFrame:
        vsm = self._load_vsm_for_compare()
        vqvi = self._load_vqvi_for_compare()

        if vsm is None and vqvi is None:
            return pd.DataFrame([{"Status": "Missing VSM and VQVI files. Run analyses first."}])

        if vsm is None:
            df = vqvi.copy()
        elif vqvi is None:
            df = vsm.copy()
        else:
            df = pd.merge(vsm, vqvi, on=["Bus", "Contingency"], how="outer")

        # Compute deltas vs Base Case for VSM
        vsm_col = self._pick_first_existing(df, ["VSM_abs_P", "VSM", "VSM_abs"])
        if vsm_col and "Bus" in df.columns and "Contingency" in df.columns:
            self._coerce_numeric(df, [vsm_col])
            base_map = (
                df[df["Contingency"] == "Base Case"]
                .dropna(subset=[vsm_col])
                .groupby("Bus")[vsm_col]
                .first()
                .to_dict()
            )
            df["VSM_base"] = df["Bus"].map(base_map)
            df["dVSM_vs_base"] = df[vsm_col] - df["VSM_base"]

        # VQVI: show delta vs 1.0 (since it's a ratio)
        if "VQVI" in df.columns:
            self._coerce_numeric(df, ["VQVI"])
            df["dVQVI_vs_1"] = df["VQVI"] - 1.0

        # Q margin delta if present
        if "Q_margin_pre" in df.columns and "Q_margin_post" in df.columns:
            self._coerce_numeric(df, ["Q_margin_pre", "Q_margin_post"])
            df["dQ_margin"] = df["Q_margin_post"] - df["Q_margin_pre"]

        # Sorting (worst first)
        sort_cols = []
        if "VQVI" in df.columns:
            sort_cols.append("VQVI")  # smaller worse
        if vsm_col:
            sort_cols.append(vsm_col)  # smaller worse
        sort_cols += [c for c in ["Bus", "Contingency"] if c in df.columns]
        if sort_cols:
            df = df.sort_values(sort_cols, ascending=True)

        return df

    def _compute_line_comparison_df(self) -> pd.DataFrame:
        li = self._load_line_indices_for_compare()
        if li is None or li.empty:
            return pd.DataFrame([{"Status": "Missing line indices files. Run line indices + contingencies first."}])

        df = li.copy()
        if "line" not in df.columns:
            return pd.DataFrame([{"Status": "Line indices file has no recognizable line column (line/line_name/Line...)." }])

        # Δ vs Base Case (per line) for key columns
        base = df[df["Contingency"] == "Base Case"].copy()
        if not base.empty:
            base = base.set_index("line")

            cols = [c for c in ["FVSI", "LQP", "NLSI", "RiskScore"] if c in df.columns]
            self._coerce_numeric(df, cols)

            for c in cols:
                m = base[c].to_dict()
                df[f"{c}_base"] = df["line"].map(m)
                df[f"d{c}_vs_base"] = df[c] - df[f"{c}_base"]

        # Sort worst first by RiskScore within each contingency if present
        if "RiskScore" in df.columns:
            self._coerce_numeric(df, ["RiskScore"])
            df = df.sort_values(["Contingency", "RiskScore"], ascending=[True, False])

        return df


    # -------------------- Config I/O --------------------

    def load_config(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f)
        except Exception as e:
            messagebox.showerror("Config Error", f"Failed to load config:\n{e}")
            return {}

    # ==================== Plots Tab ====================

    def _refresh_scenario_dropdown(self):
        # If plots tab not initialized yet, do nothing
        if not hasattr(self, "scenario_combo") or not hasattr(self, "plot_type_var"):
            return

        ptype = self.plot_type_var.get()

        if ptype == "pv":
            vals = self.pv_scenarios if self.pv_scenarios else ["(all)"]
            self.scenario_combo.config(state="readonly")
            self.scenario_combo["values"] = vals
            if self.scenario_var.get() not in vals:
                self.scenario_var.set("(all)")

        elif ptype == "qv":
            vals = self.qv_scenarios if self.qv_scenarios else ["(all)"]
            self.scenario_combo.config(state="readonly")
            self.scenario_combo["values"] = vals
            if self.scenario_var.get() not in vals:
                self.scenario_var.set("(all)")

        else:
            self.scenario_combo["values"] = ["(n/a)"]
            self.scenario_var.set("(n/a)")
            self.scenario_combo.config(state="disabled")

    def create_plots_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="📈 Plots")

        control_frame = ttk.LabelFrame(tab, text="Plot Controls", padding=10)
        control_frame.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(control_frame, text="Plot Type:").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        self.plot_type_var = tk.StringVar(value="pv")

        plot_types = ttk.Frame(control_frame)
        plot_types.grid(row=0, column=1, sticky="w", padx=5, pady=5)
        ttk.Radiobutton(plot_types, text="PV Curves", variable=self.plot_type_var, value="pv").pack(side=tk.LEFT, padx=5)
        ttk.Radiobutton(plot_types, text="QV Curves", variable=self.plot_type_var, value="qv").pack(side=tk.LEFT, padx=5)
        ttk.Radiobutton(plot_types, text="Line Indices", variable=self.plot_type_var, value="line").pack(side=tk.LEFT, padx=5)

        ttk.Label(control_frame, text="Contingency:").grid(row=1, column=0, sticky="w", padx=5, pady=5)
        self.contingency_var = tk.StringVar(value="Base Case")
        self.contingency_combo = ttk.Combobox(
            control_frame,
            textvariable=self.contingency_var,
            values=["(all)", "Base Case"],
            width=30,
            state="readonly",
        )
        self.contingency_combo.grid(row=1, column=1, sticky="w", padx=5, pady=5)

        ttk.Label(control_frame, text="Bus / Scenario:").grid(row=2, column=0, sticky="w", padx=5, pady=5)
        self.scenario_var = tk.StringVar(value="(all)")
        self.scenario_combo = ttk.Combobox(
            control_frame,
            textvariable=self.scenario_var,
            values=["(all)"],
            width=30,
            state="readonly",
        )
        self.scenario_combo.grid(row=2, column=1, sticky="w", padx=5, pady=5)


        ttk.Button(control_frame, text="📊 Generate Plot", command=self.generate_plot).grid(
            row=3, column=0, columnspan=2, pady=10
        )

        self.plot_canvas_frame = ttk.LabelFrame(tab, text="Plot Display", padding=10)
        self.plot_canvas_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        info_label = ttk.Label(
            self.plot_canvas_frame,
            text="📈 Select plot type and click 'Generate Plot' to visualize results\n\n"
                 "Available plots:\n"
                 "• PV Curves: Voltage vs Loading Factor\n"
                 "• QV Curves: Voltage vs Reactive Power\n"
                 "• Line Indices: Stability indices comparison",
            justify=tk.CENTER
        )
        info_label.pack(expand=True)
        self.current_plot_widget = info_label

        
        
        # Update dropdowns when plot type / contingency changes
        self.plot_type_var.trace_add("write", lambda *_: self._refresh_plot_dropdowns())
        self.contingency_var.trace_add("write", lambda *_: self._refresh_scenario_dropdown())

        # Initial fill from whatever CSVs exist
        self._rebuild_plot_option_lists()
        self._refresh_plot_dropdowns()

    def generate_plot(self):
        plot_type = self.plot_type_var.get()
        self.status_var.set(f"Generating {plot_type} plot...")

        try:
            if plot_type == "pv":
                self.plot_pv_curves()
            elif plot_type == "qv":
                self.plot_qv_curves()
            elif plot_type == "line":
                self.plot_line_indices()
        except FileNotFoundError as e:
            messagebox.showwarning("Data Not Found", str(e))
            self.status_var.set("Ready")
        except Exception as e:
            messagebox.showerror("Plot Error", f"Failed to generate plot:\n{e}")
            self.status_var.set("Ready")

    # -------------------- Plot helpers --------------------

    def _clean_numeric_series(self, s: pd.Series) -> pd.Series:
        """
        Robust numeric conversion for PF exports:
        - Handles list-like strings e.g. "[0, 1.084]" -> 1.084 (takes LAST number)
        - Handles German decimal comma
        - Removes units / junk
        """
        if pd.api.types.is_numeric_dtype(s):
            return s.astype(float)

        def extract_last_number(val) -> str:
            if pd.isna(val):
                return ""
            txt = str(val).strip().replace(",", ".")
            nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", txt)
            return nums[-1] if nums else ""

        x = s.map(extract_last_number)
        return pd.to_numeric(x, errors="coerce")

    def clear_plot_area(self):
        if self.current_toolbar:
            self.current_toolbar.destroy()
            self.current_toolbar = None
        if self.current_plot_widget:
            self.current_plot_widget.destroy()
            self.current_plot_widget = None
            
    def _read_csv_cached(self, filename: str) -> pd.DataFrame | None:
        """Read CSV with a simple mtime cache (avoids re-reading big files on every dropdown change)."""
        p = Path(self._get_output_dir()) / filename
        if not p.exists() or p.stat().st_size < 5:
            return None
        try:
            mtime = p.stat().st_mtime
            key = str(p)
            if key in self._csv_cache and self._csv_cache[key][0] == mtime:
                return self._csv_cache[key][1]
            df = pd.read_csv(p)
            self._csv_cache[key] = (mtime, df)
            return df
        except Exception:
            return None


    def _parse_bus_cont_from_scenario(self, s: str) -> tuple[str, str]:
        """
        If old exports have a single 'Scenario' field like:
        'Bus 5 Base Case' or '... Bus 12 ... Line 4-5 out'
        extract:
        Bus -> 'Bus 5'
        Contingency -> remaining text (or 'Base Case')
        """
        txt = (s or "").strip()
        m = re.search(r"(?i)\bBus\s*\d+\b", txt)
        if not m:
            # if no bus token, keep whole as "Bus"
            return (txt or "Bus?"), "Base Case"
        bus = m.group(0).strip()
        rest = (txt[:m.start()] + txt[m.end():]).strip(" -_|")
        cont = rest if rest else "Base Case"
        return bus, self._norm_cont(cont)


    def _normalize_points_df(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        Ensure points DF has: Bus, Contingency (and strip/normalize them).
        Works for both PV and QV point exports.
        """
        df = df.copy()

        # If Bus missing but Scenario exists, derive Bus + Contingency
        if "Bus" not in df.columns and "Scenario" in df.columns:
            parsed = df["Scenario"].astype(str).map(self._parse_bus_cont_from_scenario)
            df["Bus"] = parsed.map(lambda t: t[0])
            if "Contingency" not in df.columns:
                df["Contingency"] = parsed.map(lambda t: t[1])

        if "Bus" in df.columns:
            df["Bus"] = df["Bus"].astype(str).str.strip()

        if "Contingency" not in df.columns:
            df["Contingency"] = "Base Case"
        df["Contingency"] = df["Contingency"].astype(str).map(self._norm_cont)

        return df


    def _load_pv_points_combined(self) -> pd.DataFrame | None:
        """
        Combine base PV and all-contingencies PV points (if both exist).
        Expected files:
        - pv_results.csv
        - pv_results_all_contingencies.csv
        """
        frames = []
        for name in ["pv_results.csv", "pv_results_all_contingencies.csv"]:
            df = self._read_csv_cached(name)
            if df is None or df.empty:
                continue
            df = self._normalize_points_df(df)
            df["__source"] = name
            frames.append(df)

        if not frames:
            return None
        return pd.concat(frames, ignore_index=True)


    def _load_qv_points_combined(self) -> pd.DataFrame | None:
        """
        Combine base QV and all-contingencies QV points (if both exist).
        Expected files:
        - qv_results.csv
        - qv_results_all_contingencies.csv
        """
        frames = []
        for name in ["qv_results.csv", "qv_results_all_contingencies.csv"]:
            df = self._read_csv_cached(name)
            if df is None or df.empty:
                continue
            df = self._normalize_points_df(df)
            df["__source"] = name
            frames.append(df)

        if not frames:
            return None
        return pd.concat(frames, ignore_index=True)


    def _rebuild_plot_option_lists(self) -> None:
        """Build dropdown lists for Plot tab from available CSVs."""
        # PV
        pv = self._load_pv_points_combined()
        if pv is not None and not pv.empty:
            buses = sorted([b for b in pv["Bus"].dropna().astype(str).unique() if b.strip()])
            conts = sorted([c for c in pv["Contingency"].dropna().astype(str).unique() if c.strip()])
            # Always include Base Case if present in base file
            if "Base Case" not in conts:
                conts = ["Base Case"] + conts
            self.pv_scenarios = ["(all)"] + buses
            self.pv_contingencies = ["(all)"] + conts
        else:
            self.pv_scenarios = ["(all)"]
            self.pv_contingencies = ["(all)", "Base Case"]

        # QV
        qv = self._load_qv_points_combined()
        if qv is not None and not qv.empty:
            buses = sorted([b for b in qv["Bus"].dropna().astype(str).unique() if b.strip()])
            conts = sorted([c for c in qv["Contingency"].dropna().astype(str).unique() if c.strip()])
            if "Base Case" not in conts:
                conts = ["Base Case"] + conts
            self.qv_scenarios = ["(all)"] + buses
            self.qv_contingencies = ["(all)"] + conts
        else:
            self.qv_scenarios = ["(all)"]
            self.qv_contingencies = ["(all)", "Base Case"]

        # Line indices contingencies (use your existing combiner)
        li = self._load_line_indices_for_compare()
        if li is not None and "Contingency" in li.columns:
            conts = sorted([c for c in li["Contingency"].dropna().astype(str).unique() if c.strip()])
            self.line_contingencies = ["(all)"] + conts if conts else ["(all)", "Base Case"]
        else:
            self.line_contingencies = ["(all)", "Base Case"]


    def _refresh_contingency_dropdown(self) -> None:
        """Update contingency dropdown based on selected plot type."""
        if not hasattr(self, "contingency_combo") or not hasattr(self, "plot_type_var"):
            return

        ptype = self.plot_type_var.get()
        if ptype == "pv":
            vals = getattr(self, "pv_contingencies", ["(all)", "Base Case"])
            self.contingency_combo.config(state="readonly")
            self.contingency_combo["values"] = vals
            if self.contingency_var.get() not in vals:
                self.contingency_var.set("Base Case" if "Base Case" in vals else "(all)")

        elif ptype == "qv":
            vals = getattr(self, "qv_contingencies", ["(all)", "Base Case"])
            self.contingency_combo.config(state="readonly")
            self.contingency_combo["values"] = vals
            if self.contingency_var.get() not in vals:
                self.contingency_var.set("Base Case" if "Base Case" in vals else "(all)")

        elif ptype == "line":
            vals = getattr(self, "line_contingencies", ["(all)", "Base Case"])
            self.contingency_combo.config(state="readonly")
            self.contingency_combo["values"] = vals
            if self.contingency_var.get() not in vals:
                self.contingency_var.set("Base Case" if "Base Case" in vals else "(all)")
        else:
            self.contingency_combo["values"] = ["(n/a)"]
            self.contingency_var.set("(n/a)")
            self.contingency_combo.config(state="disabled")


    def _refresh_scenario_dropdown(self) -> None:
        """
        Scenario dropdown = Bus selector for PV/QV.
        Optionally narrow buses to the currently selected contingency.
        """
        if not hasattr(self, "scenario_combo") or not hasattr(self, "plot_type_var"):
            return

        ptype = self.plot_type_var.get()
        sel_cont = (self.contingency_var.get() or "(all)").strip()

        if ptype == "pv":
            pv = self._load_pv_points_combined()
            vals = ["(all)"]
            if pv is not None and not pv.empty:
                g = pv
                if sel_cont != "(all)" and "Contingency" in g.columns:
                    g = g[g["Contingency"].astype(str) == self._norm_cont(sel_cont)]
                buses = sorted([b for b in g["Bus"].dropna().astype(str).unique() if b.strip()])
                vals = ["(all)"] + buses if buses else ["(all)"]

            self.scenario_combo.config(state="readonly")
            self.scenario_combo["values"] = vals
            if self.scenario_var.get() not in vals:
                self.scenario_var.set("(all)")

        elif ptype == "qv":
            qv = self._load_qv_points_combined()
            vals = ["(all)"]
            if qv is not None and not qv.empty:
                g = qv
                if sel_cont != "(all)" and "Contingency" in g.columns:
                    g = g[g["Contingency"].astype(str) == self._norm_cont(sel_cont)]
                buses = sorted([b for b in g["Bus"].dropna().astype(str).unique() if b.strip()])
                vals = ["(all)"] + buses if buses else ["(all)"]

            self.scenario_combo.config(state="readonly")
            self.scenario_combo["values"] = vals
            if self.scenario_var.get() not in vals:
                self.scenario_var.set("(all)")

        else:
            # Line indices: no bus/scenario selector
            self.scenario_combo["values"] = ["(n/a)"]
            self.scenario_var.set("(n/a)")
            self.scenario_combo.config(state="disabled")


    def _refresh_plot_dropdowns(self) -> None:
        self._refresh_contingency_dropdown()
        self._refresh_scenario_dropdown()


    # -------------------- PV Plot --------------------

    def plot_pv_curves(self):
        df = self._load_pv_points_combined()
        if df is None or df.empty:
            out_dir = self._get_output_dir()
            raise FileNotFoundError(
                f"No PV point files found in {out_dir}.\n"
                f"Expected pv_results.csv and/or pv_results_all_contingencies.csv"
            )

        df = self._normalize_points_df(df)

        sel_cont = (self.contingency_var.get() or "(all)").strip()
        sel_bus = (self.scenario_var.get() or "(all)").strip()

        # Safety: if user selects (all, all), show Base Case only (otherwise you’ll plot a mess)
        if sel_cont == "(all)" and sel_bus == "(all)":
            if "Base Case" in df["Contingency"].unique():
                df = df[df["Contingency"] == "Base Case"].copy()
                self.status_var.set("PV: (all contingencies + all buses) is too large; showing Base Case only.")
            else:
                df = df.copy()

        # Filter by contingency
        if sel_cont != "(all)":
            df = df[df["Contingency"].astype(str) == self._norm_cont(sel_cont)]

        # Filter by bus
        if sel_bus != "(all)":
            sel = sel_bus.casefold()
            df = df[df["Bus"].astype(str).map(lambda s: str(s).strip().casefold()) == sel]

        if df.empty:
            raise ValueError(f"No PV rows match Bus='{sel_bus}' and Contingency='{sel_cont}'.")

        self.clear_plot_area()
        fig = Figure(figsize=(10, 6), dpi=100)
        ax = fig.add_subplot(111)

        # X axis selection
        if "Power_MW" in df.columns:
            x_col = "Power_MW"
            is_mw = True
        elif "Loading_pu" in df.columns:
            x_col = "Loading_pu"
            is_mw = False
        else:
            # heuristic fallback
            x_col = next((c for c in df.columns if "power" in c.lower() and "mw" in c.lower()), None) \
                or next((c for c in df.columns if "loading" in c.lower()), None)
            is_mw = bool(x_col and "mw" in x_col.lower())

        voltage_col = "Voltage_pu" if "Voltage_pu" in df.columns else next((c for c in df.columns if "volt" in c.lower()), None)
        if not x_col or not voltage_col:
            raise ValueError(f"Need X and Voltage columns. Found: {df.columns.tolist()}")

        df[x_col] = self._clean_numeric_series(df[x_col])
        df[voltage_col] = self._clean_numeric_series(df[voltage_col])
        df = df.dropna(subset=[x_col, voltage_col])

        if df.empty:
            raise ValueError("PV data empty after cleaning. Check pv_results*.csv formatting.")

        # If it says MW but looks like kW, fix
        if is_mw and df[x_col].max() > 20000:
            df[x_col] = df[x_col] / 1000.0

        step_col = next((c for c in df.columns if c.lower() in ["step", "index", "n", "point", "iteration"]), None)

        # Grouping logic:
        # - if a specific bus is selected but contingency is (all) -> plot one curve per contingency
        # - else -> plot one curve per bus (within selected contingency)
        if sel_bus != "(all)" and sel_cont == "(all)":
            group_by = "Contingency"
            label_prefix = "Cont="
        else:
            group_by = "Bus"
            label_prefix = ""

        for key in df[group_by].dropna().astype(str).unique():
            data = df[df[group_by].astype(str) == key].copy()
            data = data.sort_values(step_col) if step_col else data.sort_values(x_col)
            if len(data) < 2:
                continue
            step = max(1, len(data) // 150)
            sampled = data.iloc[::step].copy()
            ax.plot(sampled[x_col], sampled[voltage_col], linewidth=2.0, label=f"{label_prefix}{str(key).strip()}", linestyle="-")

        ax.legend(loc="best", fontsize=9, framealpha=0.9)
        ax.set_xlabel("Power (MW)" if is_mw else "Loading (pu)", fontsize=11)
        ax.set_ylabel("Voltage (pu)", fontsize=11)
        ax.set_title("PV Curves", fontsize=13, fontweight="bold")
        ax.grid(True, alpha=0.3, linestyle="-", linewidth=0.5)
        ax.xaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.ticklabel_format(style="plain", axis="both")
        fig.tight_layout()

        canvas = FigureCanvasTkAgg(fig, master=self.plot_canvas_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.current_toolbar = NavigationToolbar2Tk(canvas, self.plot_canvas_frame)
        self.current_toolbar.update()
        self.current_plot_widget = canvas.get_tk_widget()

        self.status_var.set(f"PV plotted | Bus={sel_bus} | Cont={sel_cont} | points={len(df)}")




    # -------------------- QV Plot (FIXED: removed qv_bus_combo/var references) --------------------

    def plot_qv_curves(self):
        df = self._load_qv_points_combined()
        if df is None or df.empty:
            out_dir = self._get_output_dir()
            raise FileNotFoundError(
                f"No QV point files found in {out_dir}.\n"
                f"Expected qv_results.csv and/or qv_results_all_contingencies.csv"
            )

        df = self._normalize_points_df(df)

        sel_cont = (self.contingency_var.get() or "(all)").strip()
        sel_bus = (self.scenario_var.get() or "(all)").strip()

        if sel_cont == "(all)" and sel_bus == "(all)":
            if "Base Case" in df["Contingency"].unique():
                df = df[df["Contingency"] == "Base Case"].copy()
                self.status_var.set("QV: (all contingencies + all buses) is too large; showing Base Case only.")

        if sel_cont != "(all)":
            df = df[df["Contingency"].astype(str) == self._norm_cont(sel_cont)]

        if sel_bus != "(all)":
            sel = sel_bus.casefold()
            df = df[df["Bus"].astype(str).map(lambda s: str(s).strip().casefold()) == sel]

        if df.empty:
            raise ValueError(f"No QV rows match Bus='{sel_bus}' and Contingency='{sel_cont}'.")

        self.clear_plot_area()
        fig = Figure(figsize=(10, 6), dpi=100)
        ax = fig.add_subplot(111)

        voltage_col = "Voltage_pu" if "Voltage_pu" in df.columns else next((c for c in df.columns if "volt" in c.lower()), None)
        q_col = "Q_Mvar" if "Q_Mvar" in df.columns else next((c for c in df.columns if c.lower().startswith("q") and "var" in c.lower()), None)
        if not voltage_col or not q_col:
            raise ValueError(f"Need Q and Voltage columns. Found: {df.columns.tolist()}")

        df[q_col] = self._clean_numeric_series(df[q_col])
        df[voltage_col] = self._clean_numeric_series(df[voltage_col])
        df = df.dropna(subset=[q_col, voltage_col])
        if df.empty:
            raise ValueError("QV data empty after cleaning. Check qv_results*.csv formatting.")

        step_col = next((c for c in df.columns if c.lower() in ["step", "index", "n", "point", "iteration"]), None)

        # Grouping logic:
        if sel_bus != "(all)" and sel_cont == "(all)":
            group_by = "Contingency"
            label_prefix = "Cont="
        else:
            group_by = "Bus"
            label_prefix = ""

        for key in df[group_by].dropna().astype(str).unique():
            data = df[df[group_by].astype(str) == key].copy()
            data = data.sort_values(step_col) if step_col else data.sort_values(voltage_col)
            if len(data) < 2:
                continue
            step = max(1, len(data) // 150)
            sampled = data.iloc[::step].copy()
            ax.plot(sampled[voltage_col], sampled[q_col], linewidth=2.0, label=f"{label_prefix}{str(key).strip()}", linestyle="-")

        ax.legend(loc="best", fontsize=8, framealpha=0.9, ncol=2)
        ax.set_xlabel("Voltage (pu)", fontsize=11)
        ax.set_ylabel("Q (MVAr)", fontsize=11)
        ax.set_title("QV Curves", fontsize=13, fontweight="bold")
        ax.grid(True, alpha=0.3, linestyle="-", linewidth=0.5)
        ax.xaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.ticklabel_format(style="plain", axis="both")
        fig.tight_layout()

        canvas = FigureCanvasTkAgg(fig, master=self.plot_canvas_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.current_toolbar = NavigationToolbar2Tk(canvas, self.plot_canvas_frame)
        self.current_toolbar.update()
        self.current_plot_widget = canvas.get_tk_widget()

        self.status_var.set(f"QV plotted | Bus={sel_bus} | Cont={sel_cont} | points={len(df)}")


    # -------------------- Line Indices Plot (unchanged) --------------------

    def plot_line_indices(self):
        out_dir = Path(self._get_output_dir())

        path_all = out_dir / "line_indices_all_contingencies.csv"
        path_base = out_dir / "line_indices.csv"
        path_pv_end = out_dir / "line_indices_pv_end_state.csv"

        frames: list[pd.DataFrame] = []
        sources: list[str] = []

        def _ok(p: Path) -> bool:
            return p.exists() and p.stat().st_size > 5

        # --- Main source: prefer all-contingencies (avoids Base Case duplication) ---
        if _ok(path_all):
            df_main = pd.read_csv(path_all)
            sources.append(path_all.name)
        elif _ok(path_base):
            df_main = pd.read_csv(path_base)
            sources.append(path_base.name)
        else:
            df_main = None

        if df_main is not None:
            if "Contingency" not in df_main.columns:
                df_main["Contingency"] = "Base Case"
            frames.append(df_main)

        # --- Add PV end-state as an extra "pseudo-contingency" dataset ---
        if _ok(path_pv_end):
            df_pv = pd.read_csv(path_pv_end)
            # force label (because it's not a real contingency)
            df_pv["Contingency"] = "PV End State"
            frames.append(df_pv)
            sources.append(path_pv_end.name)

        if not frames:
            raise FileNotFoundError(
                f"No line indices file found in {out_dir}\n"
                f"Expected line_indices_all_contingencies.csv or line_indices.csv "
                f"(and optionally line_indices_pv_end_state.csv)"
            )

        df = pd.concat(frames, ignore_index=True) if len(frames) > 1 else frames[0]

        # ---- Ensure/normalize contingency column ----
        df["Contingency"] = df["Contingency"].astype(str).map(self._norm_cont)

        # Capture available contingencies BEFORE filtering (for error messages)
        available_conts = sorted(
            [c for c in df["Contingency"].dropna().unique().tolist() if str(c).strip()]
        )

        # ---- Apply GUI contingency filter ----
        sel_cont = (self.contingency_var.get() or "(all)").strip()
        if sel_cont != "(all)":
            sel_cont_norm = self._norm_cont(sel_cont)
            df = df[df["Contingency"] == sel_cont_norm].copy()
        else:
            sel_cont_norm = "(all)"

        if df.empty:
            raise ValueError(
                f"No line indices rows match Contingency='{sel_cont}'.\n"
                f"Available contingencies in {', '.join(sources) if sources else '(unknown)'}: "
                f"{available_conts[:40]}{'...' if len(available_conts) > 40 else ''}"
            )

        self.clear_plot_area()

        # ---- Pick index columns ----
        wanted = {"FVSI", "LQP", "NLSI"}
        index_cols = [c for c in df.columns if c.upper() in wanted]
        if not index_cols:
            raise ValueError(f"No stability index columns found. Columns: {df.columns.tolist()}")

        # ---- Pick line name column ----
        line_col = None
        if "line" in df.columns:
            line_col = "line"
        elif "line_name" in df.columns:
            line_col = "line_name"

        # ---- Build compact labels like '4-5' ----
        def short_pair(text: str) -> str:
            s = str(text or "").strip()
            m = re.search(r"(\d+)\s*[-–—]\s*(\d+)", s)
            return f"{m.group(1)}-{m.group(2)}" if m else (s if s else "?")

        raw_names = (
            df[line_col].astype(str).fillna("").tolist()
            if line_col else
            [str(i) for i in range(len(df))]
        )
        short_labels = [short_pair(x) for x in raw_names]

        # ---- Disambiguate duplicates ----
        from collections import Counter, defaultdict
        counts = Counter(short_labels)
        seen = defaultdict(int)

        labels = []
        for sh, raw in zip(short_labels, raw_names):
            if counts[sh] == 1:
                labels.append(sh)
                continue

            seen[sh] += 1
            m = re.search(r"\((\d+)\)", str(raw))
            if m:
                labels.append(f"{sh}{m.group(1)}")
            else:
                k = seen[sh]
                suffix = chr(ord("a") + k - 1) if 1 <= k <= 26 else str(k)
                labels.append(f"{sh}{suffix}")

        # ---- Plotting ----
        fig = Figure(figsize=(16, 6), dpi=100, constrained_layout=True)
        x = list(range(len(df)))
        n_cols = len(index_cols)

        for i, idx_col in enumerate(index_cols, 1):
            ax = fig.add_subplot(1, n_cols, i)

            values = pd.to_numeric(df[idx_col], errors="coerce").values

            colors = []
            for v in values:
                if pd.isna(v):
                    colors.append("gray")
                elif v < 0.5:
                    colors.append("green")
                elif v < 0.8:
                    colors.append("orange")
                else:
                    colors.append("red")

            bars = ax.bar(x, values, color=colors, alpha=0.7)

            ax.set_xlabel("Line (bus-bus)", fontsize=10)
            ax.set_ylabel(idx_col, fontsize=10)
            ax.set_title(f"{idx_col} | {sel_cont_norm}", fontsize=11, fontweight="bold")
            ax.axhline(y=1.0, color="r", linestyle="--", alpha=0.5, label="Critical (1.0)")
            ax.axhline(y=0.5, color="orange", linestyle="--", alpha=0.3, label="Warning (0.5)")
            ax.grid(True, alpha=0.2, axis="y")
            ax.legend(fontsize=8)

            ax.set_xticks(x)
            ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)

            max_annot = 60
            if len(bars) <= max_annot:
                for rect, v in zip(bars, values):
                    if pd.isna(v):
                        continue
                    ax.annotate(
                        f"{float(v):.3f}",
                        xy=(rect.get_x() + rect.get_width() / 2, rect.get_height()),
                        xytext=(0, 3),
                        textcoords="offset points",
                        ha="center",
                        va="bottom",
                        fontsize=7,
                    )

        canvas = FigureCanvasTkAgg(fig, master=self.plot_canvas_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.current_toolbar = NavigationToolbar2Tk(canvas, self.plot_canvas_frame)
        self.current_toolbar.update()
        self.current_plot_widget = canvas.get_tk_widget()

        self.status_var.set(
            f"Line indices plotted | Cont={sel_cont_norm} | rows={len(df)} | src={', '.join(sources)}"
        )


def main():
    root = tk.Tk()
    app = VSAnalysisGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
