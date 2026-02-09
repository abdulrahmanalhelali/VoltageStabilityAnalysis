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
import matplotlib.pyplot as plt
from datetime import datetime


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
        self.root.title("Implementation and Analysis and of Voltage Stability Indices in Power Systems")
        self.root.geometry("1200x800")

        self.current_toolbar = None
        self.current_plot_widget = None
        self.compare_current_toolbar = None
        self.compare_current_plot_widget = None
        self.plot_holder = None
        self.compare_holder = None
        self._plot_canvas = None
        self._compare_canvas = None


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

    _NAT_SPLIT_RE = re.compile(r"(\d+)")

    def _nat_key(self, s: object):
        """Natural sort key: 'Bus 2' < 'Bus 10'."""
        parts = self._NAT_SPLIT_RE.split(str(s))
        out = []
        for p in parts:
            if p.isdigit():
                out.append(int(p))
            else:
                out.append(p.casefold())
        return out

    def _sort_labels_natural(self, labels: list[str]) -> list[str]:
        return sorted([str(x) for x in labels], key=self._nat_key)

    def _sort_conts(self, conts: list[str]) -> list[str]:
        """Keep Base Case first, natural-sort the rest."""
        conts = [str(c) for c in conts if str(c).strip()]
        rest = [c for c in conts if c != "Base Case"]
        rest = sorted(rest, key=self._nat_key)
        return (["Base Case"] if "Base Case" in conts else []) + rest

    def _pv_end_state_available(self) -> bool:
        p = Path(self._get_output_dir()) / "line_indices_pv_end_state.csv"
        return p.exists() and p.stat().st_size > 5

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

    def _suggest_plot_image_name(self, prefix: str = "plot") -> str:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")

        # Try to include context from the Plot tab (if available)
        ptype = getattr(self, "plot_type_var", None)
        ptype = ptype.get() if ptype else "plot"

        cont = getattr(self, "contingency_var", None)
        cont = cont.get().strip() if cont else "BaseCase"
        cont = re.sub(r"[^\w\-]+", "_", cont)

        bus = getattr(self, "scenario_var", None)
        bus = bus.get().strip() if bus else "all"
        bus = re.sub(r"[^\w\-]+", "_", bus)

        return f"{prefix}_{ptype}_{bus}_{cont}_{ts}.png"


    def _save_canvas_figure_as_image(self, canvas, prefix: str) -> None:
        if canvas is None:
            messagebox.showinfo("No plot", "Generate a plot first.")
            return

        fig = canvas.figure
        try:
            fig.canvas.draw_idle()
        except Exception:
            pass

        out_dir = Path(self._get_output_dir())
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

        suggested = self._suggest_plot_image_name(prefix=prefix)

        path = filedialog.asksaveasfilename(
            title="Save plot image",
            initialdir=str(out_dir),
            initialfile=suggested,
            defaultextension=".png",
            filetypes=[
                ("PNG image", "*.png"),
                ("PDF", "*.pdf"),
                ("SVG", "*.svg"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return

        try:
            fig.savefig(path, dpi=300, bbox_inches="tight")
            self.status_var.set(f"Saved plot image: {path}")
        except Exception as e:
            messagebox.showerror("Save failed", f"Could not save image:\n{type(e).__name__}: {e}")


    def save_main_plot_image(self) -> None:
        self._save_canvas_figure_as_image(self._plot_canvas, prefix="plot")


    def save_comparison_plot_image(self) -> None:
        self._save_canvas_figure_as_image(self._compare_canvas, prefix="compare")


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

    # ---------- VSM helpers ----------
    
    def _annotate_bar_tip_two_lines(
        self,
        ax,
        rect,
        top_text: str,
        bottom_text: str,
        y_max: float,
        fontsize: int = 7,
        rotation: float = 0.0,
    ):
        h = float(rect.get_height())
        if np.isnan(h):
            return

        x = rect.get_x() + rect.get_width() / 2.0

        pad_out = 0.02 * y_max if y_max > 0 else 0.02
        pad_in  = 0.03 * y_max if y_max > 0 else 0.03

        small = (h <= 0) or (abs(h) < 2.5 * pad_in)

        if small:
            ax.text(
                x, h + pad_out,
                f"{top_text}\n{bottom_text}",
                ha="center", va="bottom",
                fontsize=fontsize,
                rotation=rotation,
            )
        else:
            ax.text(
                x, h + pad_out,
                top_text,
                ha="center", va="bottom",
                fontsize=fontsize,
                rotation=rotation,
            )
            ax.text(
                x, h - pad_in,
                bottom_text,
                ha="center", va="top",
                fontsize=fontsize,
                rotation=rotation,
            )

            
    def _pick_vsm_value_col(self, df: pd.DataFrame) -> str | None:
        # extend as needed based on your exports
        return self._pick_first_existing(df, ["VSM_abs_P", "VSM", "VSM_abs", "VSM_abs_Q"])
    
    # ---------- Line Indices helpers ----------
    def _line_indices_all_pivots(self, df: pd.DataFrame) -> dict[str, pd.DataFrame]:
        """
        Returns pivots for each metric: metric -> (lines x contingencies).
        Uses WORST = max across duplicates.
        """
        metrics = ["FVSI", "LQP", "NLSI"]
        out = {}
        for m in metrics:
            if m not in df.columns:
                continue
            piv = df.pivot_table(index="line", columns="Contingency", values=m, aggfunc="max")
            out[m] = piv
        return out


    def _severity_normalize(self, piv: pd.DataFrame, critical: float = 1.0) -> pd.DataFrame:
        """
        Convert values to severity in [0,1] using a critical threshold.
        severity = clip(value/critical, 0, 1)
        """
        if critical <= 0:
            return piv
        s = piv / float(critical)
        return s.clip(lower=0.0, upper=1.0)
    
    
    def _line_indices_pivots_3(self, df: pd.DataFrame) -> dict[str, pd.DataFrame]:
        """metric -> pivot(lines x contingencies), WORST=max for duplicates."""
        metrics = ["FVSI", "LQP", "NLSI"]
        out: dict[str, pd.DataFrame] = {}
        for m in metrics:
            if m in df.columns:
                out[m] = df.pivot_table(index="line", columns="Contingency", values=m, aggfunc="max")
        return out


    def _severity_normalize(self, piv: pd.DataFrame, critical: float = 1.0) -> pd.DataFrame:
        """Map to [0..1] severity so colors are comparable across indices."""
        if critical <= 0:
            return piv
        s = piv / float(critical)
        return s.clip(lower=0.0, upper=1.0)


    def _common_line_order(self, pivs: dict[str, pd.DataFrame]) -> list[str]:
        """Order lines by worst-of-any-metric, worst first."""
        keys = [k for k in ["FVSI", "LQP", "NLSI"] if k in pivs]
        if not keys:
            return []

        worst_df = pd.DataFrame({k: pivs[k].max(axis=1, skipna=True) for k in keys})
        worst_any = worst_df.max(axis=1, skipna=True).fillna(-np.inf)
        return worst_any.sort_values(ascending=False).index.astype(str).tolist()


    def _common_cont_order(self, pivs: dict[str, pd.DataFrame]) -> list[str]:
        """Order contingencies by worst-of-any-metric, worst first."""
        keys = [k for k in ["FVSI", "LQP", "NLSI"] if k in pivs]
        if not keys:
            return []

        cont_df = pd.DataFrame({k: pivs[k].max(axis=0, skipna=True) for k in keys})
        worst_any = cont_df.max(axis=1, skipna=True).fillna(-np.inf)
        return worst_any.sort_values(ascending=False).index.astype(str).tolist()


    

    def _plot_line_indices_triplet_heatmap(
        self,
        pivs: dict[str, pd.DataFrame],
        critical: float = 1.0,   # values are normalized by this, then clipped to [0..1]
    ) -> Figure:
        # --- Validate & keep only present metrics in a stable order ---
        keys = [k for k in ["FVSI", "LQP", "NLSI"] if k in pivs and isinstance(pivs[k], pd.DataFrame)]
        if not keys:
            raise ValueError("No FVSI/LQP/NLSI pivot tables provided to _plot_line_indices_triplet_heatmap().")

        pivs = {k: pivs[k].copy() for k in keys}

        # Natural order for lines (index)
        line_order = self._sort_labels_natural(
            list({str(x).strip() for p in pivs.values() for x in p.index})
        )

        # Base Case first + natural order for contingencies (columns)
        cont_order = self._sort_conts(
            list({self._norm_cont(str(c)) for p in pivs.values() for c in p.columns})
        )


        # Fallbacks if helpers return nothing (or all NaNs)
        if not line_order:
            all_lines = set()
            for p in pivs.values():
                all_lines |= set(p.index.astype(str))
            line_order = sorted(all_lines)

        if not cont_order:
            # keep first-seen order across pivots
            seen = set()
            cont_order = []
            for p in pivs.values():
                for c in list(p.columns):
                    if c not in seen:
                        seen.add(c)
                        cont_order.append(c)

        # --- Align all pivots to the same shape and numeric dtype ---
        aligned: dict[str, pd.DataFrame] = {}
        for k, p in pivs.items():
            a = p.reindex(index=line_order, columns=cont_order)
            # robust numeric coercion
            a = a.apply(pd.to_numeric, errors="coerce")

            # normalize to severity in [0..1] so all panels share the same color scale
            if critical and critical > 0:
                a = (a / float(critical)).clip(lower=0.0, upper=1.0)

            aligned[k] = a

        lines = [str(x) for x in line_order]
        conts = [str(x) for x in cont_order]

        # --- Create figure + gridspec (with fallback) ---
        n_panels = len(keys)
        try:
            fig = Figure(figsize=(18, 7), dpi=100, constrained_layout=True)
        except TypeError:
            fig = Figure(figsize=(18, 7), dpi=100)
            try:
                fig.set_constrained_layout(True)
            except Exception:
                pass

        try:
            gs = fig.add_gridspec(1, n_panels + 1, width_ratios=[1] * n_panels + [0.05], wspace=0.10)
        except Exception:
            from matplotlib.gridspec import GridSpec
            gs = GridSpec(1, n_panels + 1, figure=fig, width_ratios=[1] * n_panels + [0.05], wspace=0.10)

        axes = [fig.add_subplot(gs[0, i]) for i in range(n_panels)]
        cax = fig.add_subplot(gs[0, n_panels])

        # Colormap (Matplotlib >= 3.8)
        cmap = plt.colormaps["viridis"]
        try:
            cmap = cmap.copy()
        except Exception:
            pass
        try:
            cmap.set_bad("#eeeeee")
        except Exception:
            pass


        vmin, vmax = 0.0, 1.0  # because we clipped to [0..1] above

        # tick density helpers
        def set_sparse_xticklabels(ax, labels, max_labels=18):
            n = len(labels)
            ax.set_xticks(list(range(n)))
            if n <= max_labels:
                ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)
            else:
                step = max(1, n // max_labels)
                out = [lab if (i % step == 0) else "" for i, lab in enumerate(labels)]
                ax.set_xticklabels(out, rotation=45, ha="right", fontsize=8)

        def set_sparse_yticklabels(ax, labels, max_labels=60):
            n = len(labels)
            ax.set_yticks(list(range(n)))
            if n <= max_labels:
                ax.set_yticklabels(labels, fontsize=8)
            else:
                step = max(1, n // max_labels)
                out = [lab if (i % step == 0) else "" for i, lab in enumerate(labels)]
                ax.set_yticklabels(out, fontsize=8)

        im_for_cbar = None

        for ax, k in zip(axes, keys):
            p = aligned[k]
            mat = np.ma.masked_invalid(p.to_numpy(dtype=float))

            im = ax.imshow(
                mat,
                aspect="auto",
                interpolation="nearest",
                cmap=cmap,
                vmin=vmin,
                vmax=vmax,
            )
            if im_for_cbar is None:
                im_for_cbar = im

            ax.set_title(k, fontweight="bold", fontsize=13)
            set_sparse_xticklabels(ax, conts, max_labels=18)

            if ax is axes[0]:
                set_sparse_yticklabels(ax, lines, max_labels=60)
            else:
                ax.set_yticks(list(range(len(lines))))
                ax.set_yticklabels([""] * len(lines))

            # light cell grid (can be expensive if huge; remove if performance suffers)
            ax.set_xticks(np.arange(-0.5, len(conts), 1), minor=True)
            ax.set_yticks(np.arange(-0.5, len(lines), 1), minor=True)
            ax.grid(which="minor", linewidth=0.3, alpha=0.25)
            ax.tick_params(which="minor", bottom=False, left=False)

        # one shared colorbar
        cb = fig.colorbar(im_for_cbar, cax=cax)
        cb.set_label("")  # keep empty as you wanted

        fig.suptitle("Line Indices — Lines × Contingencies", fontweight="bold", fontsize=14)
        fig.text(0.5, 0.02, "Contingency", ha="center", fontsize=11)
        fig.text(0.01, 0.5, "Line", va="center", rotation="vertical", fontsize=11)

        return fig




    def _plot_line_indices_3panel_worstcase_per_line(self, pivs: dict[str, pd.DataFrame]) -> Figure:
        keys = [k for k in ["FVSI", "LQP", "NLSI"] if k in pivs]
        if not keys:
            raise ValueError("No FVSI/LQP/NLSI data to plot.")

        line_order = self._sort_labels_natural(
            list({str(x).strip() for p in pivs.values() for x in p.index})
        )

        fig = Figure(figsize=(18, 7), dpi=100)

        for i, k in enumerate(keys, 1):
            ax = fig.add_subplot(1, len(keys), i)
            piv = pivs[k].reindex(index=line_order)

            worst_val = piv.max(axis=1, skipna=True)
            worst_cont = piv.idxmax(axis=1)

            # keep the same line ordering across panels (already worst-any first)
            y = worst_val.values
            lines = worst_val.index.astype(str).tolist()

            x = list(range(len(lines)))
            bars = ax.bar(x, y)

            ax.set_title(f"Worst Contingency per Line — {k}", fontweight="bold")
            ax.set_xlabel("Line")
            ax.set_ylabel(f"{k} (larger = worse)")
            ax.grid(True, axis="y", alpha=0.2)

            # x labels (skip if too many)
            ax.set_xticks(x)
            if len(lines) <= 60:
                ax.set_xticklabels(lines, rotation=45, ha="right", fontsize=8)
            else:
                step_lbl = max(1, len(lines) // 60)
                labels = [ln if (j % step_lbl == 0) else "" for j, ln in enumerate(lines)]
                ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)

            y_max = float(np.nanmax(y)) if len(y) else 1.0
            if y_max > 0:
                ax.set_ylim(0, y_max * 1.35)

            # annotate (downsample if huge)
            max_annot = 120
            step_annot = 1 if len(lines) <= max_annot else max(1, len(lines) // max_annot)

            for j, rect in enumerate(bars):
                if j % step_annot != 0:
                    continue
                v = y[j]
                if pd.isna(v):
                    continue
                cont = str(worst_cont.iloc[j])
                self._annotate_bar_tip_two_lines(
                    ax, rect,
                    top_text=cont,              # contingency above tip
                    bottom_text=f"{float(v):.4f}",  # value below tip (inside near top) or both above if small
                    y_max=y_max,
                    fontsize=7,
                )

        fig.tight_layout()
        return fig


    def _plot_line_indices_3panel_worst_line_per_contingency(self, pivs: dict[str, pd.DataFrame]) -> Figure:
        keys = [k for k in ["FVSI", "LQP", "NLSI"] if k in pivs]
        if not keys:
            raise ValueError("No FVSI/LQP/NLSI data to plot.")

        cont_order = self._sort_conts(
            list({self._norm_cont(str(c)) for p in pivs.values() for c in p.columns})
        )

        fig = Figure(figsize=(18, 7), dpi=100)

        for i, k in enumerate(keys, 1):
            ax = fig.add_subplot(1, len(keys), i)
            piv = pivs[k].reindex(columns=cont_order)

            max_vals = piv.max(axis=0, skipna=True)
            max_line = piv.idxmax(axis=0)

            conts = max_vals.index.astype(str).tolist()
            y = max_vals.values

            x = list(range(len(conts)))
            bars = ax.bar(x, y)

            ax.set_title(f"Worst Line per Contingency — {k}", fontweight="bold")
            ax.set_xlabel("Contingency")
            ax.set_ylabel(f"{k} (larger = worse)")
            ax.grid(True, axis="y", alpha=0.2)

            ax.set_xticks(x)
            ax.set_xticklabels(conts, rotation=45, ha="right", fontsize=8)

            y_max = float(np.nanmax(y)) if len(y) else 1.0
            if y_max > 0:
                ax.set_ylim(0, y_max * 1.35)

            # annotate (downsample if many contingencies)
            max_annot = 80
            step_annot = 1 if len(conts) <= max_annot else max(1, len(conts) // max_annot)

            for j, rect in enumerate(bars):
                if j % step_annot != 0:
                    continue
                v = y[j]
                if pd.isna(v):
                    continue
                ln = str(max_line.iloc[j])
                self._annotate_bar_tip_two_lines(
                    ax, rect,
                    top_text=ln,                  # line above tip
                    bottom_text=f"{float(v):.4f}", # value below tip (inside) or both above if small
                    y_max=y_max,
                    fontsize=7,
                    rotation=45,
                )

        fig.tight_layout()
        return fig




    # ---------- Load metric bundles ----------
    
    def _load_vsm_for_compare(self) -> pd.DataFrame | None:
        # prefer all-contingencies (more useful for comparison)
        for name in ["vsm_all_contingencies.csv", "vsm_results.csv"]:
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
            
        """
        stressed = self._safe_read_csv("line_indices_pv_end_state.csv")
        if stressed is not None and not stressed.empty:
            if "Contingency" not in stressed.columns:
                stressed["Contingency"] = "PV End State"
            stressed["__source"] = "line_indices_pv_end_state.csv"
            frames.append(stressed)
        """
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

        return li

    # ==================== Comparison Tab (PLOTS) ====================

    def create_comparison_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="🧩 Comparison")

        ctrl = ttk.LabelFrame(tab, text="Comparison Plot Controls", padding=10)
        ctrl.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(ctrl, text="Metric:").grid(row=0, column=0, sticky="w", padx=5, pady=5)
        self.comp_metric_var = tk.StringVar(value="VQVI")
        self.comp_metric_combo = ttk.Combobox(
            ctrl,
            textvariable=self.comp_metric_var,
            values=["VQVI", "VSM", "Line Indices (FVSI, LQP, NLSI)"],
            state="readonly",
            width=18,
        )
        self.comp_metric_combo.grid(row=0, column=1, sticky="w", padx=5, pady=5)

        ttk.Label(ctrl, text="Plot:").grid(row=0, column=2, sticky="w", padx=(15, 5), pady=5)
        self.comp_plot_var = tk.StringVar(value="Heatmap (buses x contingencies)")
        self.comp_plot_combo = ttk.Combobox(
            ctrl,
            textvariable=self.comp_plot_var,
            values=[
                "Heatmap (buses x contingencies)",
                "Worst contingency per bus/line",
                "Worst bus/line per contingency",
            ],
            state="readonly",
            width=45,
        )
        self.comp_plot_combo.grid(row=0, column=3, sticky="w", padx=5, pady=5)

        ttk.Button(ctrl, text="📊 Generate", command=self.generate_comparison_plot).grid(
            row=1, column=0, columnspan=4, pady=8
        )

        self.compare_canvas_frame = ttk.LabelFrame(tab, text="Comparison Plot", padding=10)
        self.compare_canvas_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(0, 10))

        # Dedicated holder: row0=canvas, row1=toolbar
        self.compare_holder = ttk.Frame(self.compare_canvas_frame)
        self.compare_holder.pack(fill=tk.BOTH, expand=True)
        self.compare_holder.rowconfigure(0, weight=1)
        self.compare_holder.columnconfigure(0, weight=1)

        info = ttk.Label(
            self.compare_holder,
            text=(
                "Pick a metric + plot type, then click Generate.\n\n",
            ),
            justify=tk.CENTER,
        )
        info.grid(row=0, column=0, sticky="nsew")
        self.compare_current_plot_widget = info
        self.compare_current_toolbar = None


    def clear_comparison_plot_area(self):
        self._plot_canvas = None
        if getattr(self, "compare_current_toolbar", None) is not None:
            self.compare_current_toolbar.destroy()
            self.compare_current_toolbar = None
        if getattr(self, "compare_current_plot_widget", None) is not None:
            self.compare_current_plot_widget.destroy()
            self.compare_current_plot_widget = None

    def _render_plot_figure(self, fig: Figure):
        self.clear_plot_area()

        # Ensure holder exists
        if not getattr(self, "plot_holder", None):
            self.plot_holder = ttk.Frame(self.plot_canvas_frame)
            self.plot_holder.pack(fill=tk.BOTH, expand=True)
            self.plot_holder.rowconfigure(0, weight=1)
            self.plot_holder.rowconfigure(1, weight=0)
            self.plot_holder.columnconfigure(0, weight=1)

        canvas = FigureCanvasTkAgg(fig, master=self.plot_holder)
        self._plot_canvas = canvas

        w = canvas.get_tk_widget()
        w.grid(row=0, column=0, sticky="nsew")

        # IMPORTANT: pack_toolbar=False so it doesn't auto-pack somewhere else
        # Toolbar row: toolbar on left, screenshot button on right
        toolbar_row = ttk.Frame(self.plot_holder)
        toolbar_row.grid(row=1, column=0, sticky="ew")
        toolbar_row.columnconfigure(0, weight=1)

        try:
            tb = NavigationToolbar2Tk(canvas, toolbar_row, pack_toolbar=False)
        except TypeError:
            tb = NavigationToolbar2Tk(canvas, toolbar_row)

        tb.update()
        # Pack toolbar inside toolbar_row
        tb.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Button(
            toolbar_row,
            text="📷 Screenshot",
            command=self.save_main_plot_image
        ).pack(side=tk.RIGHT, padx=(8, 0))

        canvas.draw()


        self.current_toolbar = tb
        self.current_plot_widget = w

        # --- Resize handling (so the plot uses the full available space) ---
        self._plot_resize_job = None

        def _on_resize(event):
            if self._plot_resize_job is not None:
                w.after_cancel(self._plot_resize_job)

            def _do():
                width = max(200, w.winfo_width())
                height = max(200, w.winfo_height())

                fig.set_size_inches(width / fig.dpi, height / fig.dpi, forward=True)

                try:
                    if hasattr(fig, "get_constrained_layout") and fig.get_constrained_layout():
                        pass
                    else:
                        fig.tight_layout()
                except Exception:
                    pass

                canvas.draw_idle()

            self._plot_resize_job = w.after(80, _do)

        w.bind("<Configure>", _on_resize)



    def generate_comparison_plot(self):
        metric = (self.comp_metric_var.get() or "").strip()
        plot_kind = (self.comp_plot_var.get() or "").strip()

        if metric == "VQVI":
            df = self._load_vqvi_for_compare()
            if df is None or df.empty:
                out_dir = self._get_output_dir()
                messagebox.showwarning("Data Not Found", f"No VQVI data found in {out_dir}.")
                return

            df = self._ensure_bus_cont(df)
            self._coerce_numeric(df, ["VQVI"])
            df = df.dropna(subset=["Bus", "Contingency", "VQVI"])
            if df.empty:
                messagebox.showwarning("Empty", "VQVI data is empty after cleaning.")
                return

            piv = df.pivot_table(index="Bus", columns="Contingency", values="VQVI", aggfunc="min")
            # Natural sort buses and contingencies (Base Case first)
            piv = piv.reindex(
                index=self._sort_labels_natural(piv.index.astype(str).tolist()),
                columns=self._sort_conts(piv.columns.astype(str).tolist()),
            )

            # sort buses by worst-case (min)
            worst_bus_val = piv.min(axis=1, skipna=True)
            piv = piv.loc[worst_bus_val.sort_values(ascending=True).index]

            if plot_kind == "Heatmap (buses x contingencies)":
                fig = self._plot_metric_heatmap(
                    piv,
                    title="VQVI Heatmap (Buses x Contingencies)",
                    cbar_label="VQVI (smaller = worse)",
                    good_is_low=False,   # higher is better -> dark blue should mean good
                )
            elif plot_kind == "Worst contingency per bus/line":
                fig = self._plot_metric_worstcase_per_bus(piv, metric_name="VQVI")
            elif plot_kind == "Worst bus/line per contingency":
                fig = self._plot_metric_worst_bus_per_contingency(piv, metric_name="VQVI")
            else:
                messagebox.showwarning("Unknown plot", f"Unknown plot kind: {plot_kind}")
                return

            self._render_comparison_figure(fig)
            return

        if metric == "VSM":
            df = self._load_vsm_for_compare()
            if df is None or df.empty:
                out_dir = self._get_output_dir()
                messagebox.showwarning("Data Not Found", f"No VSM data found in {out_dir}.")
                return

            df = self._ensure_bus_cont(df)

            vsm_col = self._pick_vsm_value_col(df)
            if not vsm_col:
                messagebox.showwarning("Missing column", f"Could not find a VSM column in: {df.columns.tolist()}")
                return

            self._coerce_numeric(df, [vsm_col])
            df = df.dropna(subset=["Bus", "Contingency", vsm_col])
            if df.empty:
                messagebox.showwarning("Empty", "VSM data is empty after cleaning.")
                return

            piv = df.pivot_table(index="Bus", columns="Contingency", values=vsm_col, aggfunc="min")

            # sort buses by worst-case (min)
            worst_bus_val = piv.min(axis=1, skipna=True)
            piv = piv.loc[worst_bus_val.sort_values(ascending=True).index]

            if plot_kind == "Heatmap (buses x contingencies)":
                fig = self._plot_metric_heatmap(
                    piv,
                    title=f"VSM Heatmap (Buses x Contingencies) [{vsm_col}]",
                    cbar_label=f"{vsm_col} (smaller = worse)",
                    good_is_low=False,   # higher is better -> dark blue should mean good
                )

            elif plot_kind == "Worst contingency per bus/line":
                fig = self._plot_metric_worstcase_per_bus(piv, metric_name=vsm_col)
            elif plot_kind == "Worst bus/line per contingency":
                fig = self._plot_metric_worst_bus_per_contingency(piv, metric_name=vsm_col)
            else:
                messagebox.showwarning("Unknown plot", f"Unknown plot kind: {plot_kind}")
                return

            self._render_comparison_figure(fig)
            return
        
        # -------- Line Indices --------
        if metric == "Line Indices (FVSI, LQP, NLSI)":
            df = self._load_line_indices_for_compare()
            if df is None or df.empty:
                messagebox.showwarning("Data Not Found", f"No line indices data found in {self._get_output_dir()}.")
                return

            df = df.copy()
            if "line" not in df.columns:
                messagebox.showwarning("Missing column", f"Line indices data has no 'line' column. Columns: {df.columns.tolist()}")
                return

            if "Contingency" not in df.columns:
                df["Contingency"] = "Base Case"

            df["line"] = df["line"].astype(str).str.strip()
            df["Contingency"] = df["Contingency"].astype(str).map(self._norm_cont)

            # numeric coercion (RiskScore is gone)
            self._coerce_numeric(df, ["FVSI", "LQP", "NLSI"])
            df = df.dropna(subset=["line", "Contingency"])
            if df.empty:
                messagebox.showwarning("Empty", "Line indices data is empty after cleaning.")
                return

            pivs = self._line_indices_pivots_3(df)
            if not pivs:
                messagebox.showwarning("Empty", "No FVSI/LQP/NLSI columns found in line indices export.")
                return

            # Map your existing plot labels to the correct “worst” logic for line indices (MAX = worst)
            if plot_kind == "Heatmap (buses x contingencies)":
                fig = self._plot_line_indices_triplet_heatmap(pivs)
            elif plot_kind == "Worst contingency per bus/line":
                fig = self._plot_line_indices_3panel_worstcase_per_line(pivs)
            elif plot_kind == "Worst bus/line per contingency":
                fig = self._plot_line_indices_3panel_worst_line_per_contingency(pivs)
            else:
                messagebox.showwarning("Unknown plot", f"Unknown plot kind: {plot_kind}")
                return

            self._render_comparison_figure(fig)
            return



        messagebox.showwarning("Not implemented", f"Metric '{metric}' is not implemented yet.")


    def _plot_metric_worstcase_per_bus(self, piv: pd.DataFrame, metric_name: str) -> Figure:
        worst_val = piv.min(axis=1, skipna=True)
        worst_key = piv.idxmin(axis=1)  # contingency that caused the min

        # keep values, but order bars by bus label (natural)
        order = self._sort_labels_natural(worst_val.index.astype(str).tolist())
        worst_val = worst_val.reindex(order)
        worst_key = worst_key.reindex(order)


        buses = worst_val.index.astype(str).tolist()
        y = worst_val.values

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        x = list(range(len(buses)))
        bars = ax.bar(x, y)

        ax.set_xticks(x)
        if len(buses) <= 60:
            ax.set_xticklabels(buses, rotation=45, ha="right", fontsize=8)
        else:
            step_lbl = max(1, len(buses) // 60)
            labels = [b if (i % step_lbl == 0) else "" for i, b in enumerate(buses)]
            ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)

        ax.set_title(f"Worst Contingency per Bus — {metric_name}", fontweight="bold")
        ax.set_xlabel("Bus")
        ax.set_ylabel(f"{metric_name} (smaller = worse)")
        ax.grid(True, axis="y", alpha=0.2)

        y_max = float(np.nanmax(y)) if len(y) else 1.0
        if y_max > 0:
            ax.set_ylim(0, y_max * 1.35)

        def _short(s: str, n: int = 22) -> str:
            s = str(s)
            return s if len(s) <= n else (s[: n - 1] + "…")

        # annotate (downsample if too many)
        max_annot = 120
        step_annot = 1 if len(buses) <= max_annot else max(1, len(buses) // max_annot)

        for i, rect in enumerate(bars):
            if i % step_annot != 0:
                continue
            v = y[i]
            if pd.isna(v):
                continue
            cont = _short(str(worst_key.iloc[i]), 26)

            self._annotate_bar_tip_two_lines(
                ax,
                rect,
                top_text=cont,
                bottom_text=f"{float(v):.4f}",
                y_max=y_max,
                fontsize=7,
            )

        crit_bus = worst_val.idxmin()
        crit_val = float(worst_val.loc[crit_bus])
        crit_cont = str(worst_key.loc[crit_bus])
        self.status_var.set(f"Most critical bus: {crit_bus} | {metric_name}={crit_val:.4f} | at contingency: {crit_cont}")

        fig.tight_layout()
        return fig

    def _plot_metric_worst_bus_per_contingency(self, piv: pd.DataFrame, metric_name: str) -> Figure:
        min_vals = piv.min(axis=0, skipna=True)
        min_bus  = piv.idxmin(axis=0)
        order = self._sort_conts(min_vals.index.astype(str).tolist())
        min_vals = min_vals.reindex(order)
        min_bus  = min_bus.reindex(order)

        conts = min_vals.index.astype(str).tolist()
        y = min_vals.values

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        x = list(range(len(conts)))
        bars = ax.bar(x, y)

        ax.set_xticks(x)
        ax.set_xticklabels(conts, rotation=45, ha="right", fontsize=8)

        ax.set_title(f"Worst Bus per Contingency — {metric_name}", fontweight="bold")
        ax.set_xlabel("Contingency")
        ax.set_ylabel(f"{metric_name} (smaller = worse)")
        ax.grid(True, axis="y", alpha=0.2)

        y_max = float(np.nanmax(y)) if len(y) else 1.0
        if y_max > 0:
            ax.set_ylim(0, y_max * 1.35)

        def _short(s: str, n: int = 18) -> str:
            s = str(s)
            return s if len(s) <= n else (s[: n - 1] + "…")

        max_annot = 80
        step_annot = 1 if len(conts) <= max_annot else max(1, len(conts) // max_annot)

        for i, rect in enumerate(bars):
            if i % step_annot != 0:
                continue
            v = y[i]
            if pd.isna(v):
                continue

            bus = _short(str(min_bus.iloc[i]), 20)

            self._annotate_bar_tip_two_lines(
                ax,
                rect,
                top_text=bus,
                bottom_text=f"{float(v):.4f}",
                y_max=y_max,
                fontsize=8,
            )

        worst_c = min_vals.idxmin()
        worst_v = float(min_vals.loc[worst_c])
        worst_b = str(min_bus.loc[worst_c])
        self.status_var.set(f"Worst contingency overall: {worst_c} | Bus={worst_b} | {metric_name}={worst_v:.4f}")

        fig.tight_layout()
        return fig

    def _get_heatmap_cmap(self, good_is_low: bool = True):
        """
        Heatmap colormap so that:
        - good_is_low=True  -> low values are GOOD (dark blue), high are BAD (warm)
        - good_is_low=False -> high values are GOOD (dark blue), low are BAD (warm)
        """
        name = "viridis" if good_is_low else "viridis_r"
        try:
            cmap = plt.colormaps[name]   # Matplotlib >= 3.7/3.8
        except Exception:
            cmap = plt.get_cmap(name)    # fallback

        # Make NaNs look neutral (not scary-black)
        try:
            cmap = cmap.copy()
            cmap.set_bad("#eeeeee")
        except Exception:
            pass

        return cmap


    def _plot_metric_heatmap(
        self,
        piv: pd.DataFrame,
        title: str,
        cbar_label: str,
        good_is_low: bool = True,
    ) -> Figure:
        buses = piv.index.astype(str).tolist()
        conts = piv.columns.astype(str).tolist()

        # Robust numeric + handle NaNs nicely
        arr = piv.to_numpy(dtype=float, copy=True)
        mat = np.ma.masked_invalid(arr)

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        cmap = self._get_heatmap_cmap(good_is_low=good_is_low)

        im = ax.imshow(mat, aspect="auto", interpolation="nearest", cmap=cmap)
        cb = fig.colorbar(im, ax=ax, shrink=0.9, pad=0.02)
        cb.set_label(cbar_label)

        ax.set_title(title, fontweight="bold")
        ax.set_xlabel("Contingency")
        ax.set_ylabel("Bus")

        ax.set_xticks(list(range(len(conts))))
        ax.set_xticklabels(conts, rotation=45, ha="right", fontsize=8)

        ax.set_yticks(list(range(len(buses))))
        if len(buses) <= 60:
            ax.set_yticklabels(buses, fontsize=8)
        else:
            step = max(1, len(buses) // 60)
            labels = [b if (i % step == 0) else "" for i, b in enumerate(buses)]
            ax.set_yticklabels(labels, fontsize=8)

        fig.tight_layout()
        return fig



    def _plot_vqvi_heatmap(self, piv: pd.DataFrame) -> Figure:
        # piv index=buses, columns=contingencies, values=VQVI
        buses = piv.index.astype(str).tolist()
        conts = piv.columns.astype(str).tolist()
        mat = piv.values

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        im = ax.imshow(mat, aspect="auto", interpolation="nearest")
        cb = fig.colorbar(im, ax=ax, shrink=0.9, pad=0.02)
        cb.set_label("VQVI (smaller = worse)")

        ax.set_title("VQVI Heatmap (Buses x Contingencies)", fontweight="bold")
        ax.set_xlabel("Contingency")
        ax.set_ylabel("Bus")

        # X ticks: contingencies
        ax.set_xticks(list(range(len(conts))))
        ax.set_xticklabels(conts, rotation=45, ha="right", fontsize=8)

        # Y ticks: buses (skip labels if too many)
        ax.set_yticks(list(range(len(buses))))
        if len(buses) <= 60:
            ax.set_yticklabels(buses, fontsize=8)
        else:
            step = max(1, len(buses) // 60)
            labels = [b if (i % step == 0) else "" for i, b in enumerate(buses)]
            ax.set_yticklabels(labels, fontsize=8)

        fig.tight_layout()
        return fig


    def _plot_vqvi_worstcase_per_bus(self, piv: pd.DataFrame) -> Figure:
        # Worst-case for each bus = min across contingencies
        worst_val = piv.min(axis=1, skipna=True)
        worst_cont = piv.idxmin(axis=1)

        # align both in the same order
        worst_val = worst_val.sort_values(ascending=True)
        worst_cont = worst_cont.loc[worst_val.index]

        buses = worst_val.index.astype(str).tolist()
        y = worst_val.values

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        x = list(range(len(buses)))
        bars = ax.bar(x, y)

        # X tick labels (keep your old skipping logic)
        ax.set_xticks(x)
        if len(buses) <= 60:
            ax.set_xticklabels(buses, rotation=45, ha="right", fontsize=8)
        else:
            step_lbl = max(1, len(buses) // 60)
            labels = [b if (i % step_lbl == 0) else "" for i, b in enumerate(buses)]
            ax.set_xticklabels(labels, rotation=45, ha="right", fontsize=8)

        ax.set_title("Worst Contingency per Bus — VQVI", fontweight="bold")
        ax.set_xlabel("Bus")
        ax.set_ylabel("VQVI (smaller = worse)")
        ax.grid(True, axis="y", alpha=0.2)

        # Headroom so above-tip labels don't clip
        y_max = float(np.nanmax(y)) if len(y) else 1.0
        if y_max > 0:
            ax.set_ylim(0, y_max * 1.35)

        def _short(s: str, n: int = 22) -> str:
            s = str(s)
            return s if len(s) <= n else (s[: n - 1] + "…")

        # Annotation density control (still plots ALL bars)
        max_annot = 120
        step_annot = 1 if len(buses) <= max_annot else max(1, len(buses) // max_annot)
        rot = 0 if len(buses) <= 25 else 90

        # Spacing
        pad_out = 0.012 * y_max if y_max > 0 else 0.02   # above-tip offset
        pad_in  = 0.020 * y_max if y_max > 0 else 0.03   # inside offset from top
        min_inside = 2.5 * pad_in                         # minimum bar height to place value inside

        for i, rect in enumerate(bars):
            if i % step_annot != 0:
                continue

            v = y[i]
            if pd.isna(v):
                continue

            cont = _short(str(worst_cont.iloc[i]), 26)
            cx = rect.get_x() + rect.get_width() / 2

            if float(v) >= min_inside:
                # 1) contingency ABOVE the tip (outside)
                ax.text(
                    cx,
                    float(v) + pad_out,
                    cont,
                    ha="center",
                    va="bottom",
                    fontsize=7,
                    rotation=rot,
                )
                # 2) value just BELOW the tip (inside bar, near the top)
                ax.text(
                    cx,
                    float(v) - pad_in,
                    f"{float(v):.4f}",
                    ha="center",
                    va="top",
                    fontsize=7,
                    rotation=rot,
                )
            else:
                # Bar too small → keep BOTH above
                ax.text(
                    cx,
                    float(v) + pad_out,
                    f"{cont}\n{float(v):.4f}",
                    ha="center",
                    va="bottom",
                    fontsize=7,
                    rotation=rot,
                )

        # Status bar: most critical bus
        crit_bus = worst_val.idxmin()
        crit_val = float(worst_val.loc[crit_bus])
        crit_c = str(worst_cont.loc[crit_bus])

        if step_annot > 1:
            self.status_var.set(
                f"Most critical bus: {crit_bus} | VQVI={crit_val:.4f} | at contingency: {crit_c} "
                f"| annotations downsampled (every {step_annot} bars)"
            )
        else:
            self.status_var.set(f"Most critical bus: {crit_bus} | VQVI={crit_val:.4f} | at contingency: {crit_c}")

        fig.tight_layout()
        return fig




    def _plot_vqvi_worst_bus_per_contingency(self, piv: pd.DataFrame) -> Figure:
        # For each contingency: find min VQVI and which bus causes it
        min_vals = piv.min(axis=0, skipna=True)
        min_bus = piv.idxmin(axis=0)

        conts = min_vals.index.astype(str).tolist()
        y = min_vals.values

        fig = Figure(figsize=(18, 7), dpi=100)
        ax = fig.add_subplot(111)

        x = list(range(len(conts)))
        bars = ax.bar(x, y)

        ax.set_xticks(x)
        ax.set_xticklabels(conts, rotation=45, ha="right", fontsize=8)

        ax.set_title("Worst Bus per Contingency (min VQVI)", fontweight="bold")
        ax.set_xlabel("Contingency")
        ax.set_ylabel("VQVI (smaller = worse)")
        ax.grid(True, axis="y", alpha=0.2)

        # Headroom for above-tip labels
        y_max = float(np.nanmax(y)) if len(y) else 1.0
        if y_max > 0:
            ax.set_ylim(0, y_max * 1.30)

        def _short(s: str, n: int = 18) -> str:
            s = str(s)
            return s if len(s) <= n else (s[: n - 1] + "…")

        max_annot = 80
        step_annot = 1 if len(conts) <= max_annot else max(1, len(conts) // max_annot)

        pad_out = 0.012 * y_max if y_max > 0 else 0.02
        pad_in  = 0.020 * y_max if y_max > 0 else 0.03
        min_inside = 2.5 * pad_in

        for i, rect in enumerate(bars):
            if i % step_annot != 0:
                continue

            v = y[i]
            if pd.isna(v):
                continue

            bus = _short(str(min_bus.iloc[i]), 22)
            cx = rect.get_x() + rect.get_width() / 2

            if float(v) >= min_inside:
                # 1) bus name ABOVE the tip (outside)
                ax.text(
                    cx,
                    float(v) + pad_out,
                    bus,
                    ha="center",
                    va="bottom",
                    fontsize=8,
                )
                # 2) value just BELOW the tip (inside bar)
                ax.text(
                    cx,
                    float(v) - pad_in,
                    f"{float(v):.4f}",
                    ha="center",
                    va="top",
                    fontsize=8,
                )
            else:
                # Bar too small → BOTH above
                ax.text(
                    cx,
                    float(v) + pad_out,
                    f"{bus}\n{float(v):.4f}",
                    ha="center",
                    va="bottom",
                    fontsize=8,
                )

        # status: worst contingency overall
        worst_c = min_vals.idxmin()
        worst_v = float(min_vals.loc[worst_c])
        worst_b = str(min_bus.loc[worst_c])

        if step_annot > 1:
            self.status_var.set(
                f"Worst contingency overall: {worst_c} | Bus={worst_b} | VQVI={worst_v:.4f} "
                f"| annotations downsampled (every {step_annot} bars)"
            )
        else:
            self.status_var.set(f"Worst contingency overall: {worst_c} | Bus={worst_b} | VQVI={worst_v:.4f}")

        fig.tight_layout()
        return fig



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

        # Dedicated holder: row0=canvas, row1=toolbar
        self.plot_holder = ttk.Frame(self.plot_canvas_frame)
        self.plot_holder.pack(fill=tk.BOTH, expand=True)
        self.plot_holder.rowconfigure(0, weight=1)
        self.plot_holder.columnconfigure(0, weight=1)
        self.plot_holder.rowconfigure(1, weight=0)  # toolbar row

        info_label = ttk.Label(
            self.plot_holder,
            text="📈 Select plot type and click 'Generate Plot' to visualize results\n\n",
            justify=tk.CENTER
        )
        info_label.grid(row=0, column=0, sticky="nsew")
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
        self._plot_canvas = None

        # Destroy toolbar and canvas widget if tracked
        if getattr(self, "current_toolbar", None) is not None:
            try:
                self.current_toolbar.destroy()
            except Exception:
                pass
            self.current_toolbar = None

        if getattr(self, "current_plot_widget", None) is not None:
            try:
                self.current_plot_widget.destroy()
            except Exception:
                pass
            self.current_plot_widget = None

        # Safety: wipe anything left inside plot_holder (prevents empty-space artifacts)
        if getattr(self, "plot_holder", None) is not None:
            for child in self.plot_holder.winfo_children():
                try:
                    child.destroy()
                except Exception:
                    pass

            
    def _render_comparison_figure(self, fig: Figure):
        self.clear_comparison_plot_area()

        if not getattr(self, "compare_holder", None):
            self.compare_holder = ttk.Frame(self.compare_canvas_frame)
            self.compare_holder.pack(fill=tk.BOTH, expand=True)
            self.compare_holder.rowconfigure(0, weight=1)
            self.compare_holder.columnconfigure(0, weight=1)

        canvas = FigureCanvasTkAgg(fig, master=self.compare_holder)
        self._compare_canvas = canvas

        w = canvas.get_tk_widget()
        w.grid(row=0, column=0, sticky="nsew")

        toolbar_row = ttk.Frame(self.compare_holder)
        toolbar_row.grid(row=1, column=0, sticky="ew")
        toolbar_row.columnconfigure(0, weight=1)

        self.compare_current_toolbar = NavigationToolbar2Tk(canvas, toolbar_row, pack_toolbar=False)
        self.compare_current_toolbar.update()
        self.compare_current_toolbar.pack(side=tk.LEFT, fill=tk.X, expand=True)

        ttk.Button(
            toolbar_row,
            text="📷 Screenshot",
            command=self.save_comparison_plot_image
        ).pack(side=tk.RIGHT, padx=(8, 0))

        canvas.draw()
        self.compare_current_plot_widget = w


        # --- Make the figure follow the available widget size ---
        self._cmp_resize_job = None

        def _on_resize(event):
            if self._cmp_resize_job is not None:
                w.after_cancel(self._cmp_resize_job)

            def _do():
                width = max(200, w.winfo_width())
                height = max(200, w.winfo_height())

                fig.set_size_inches(width / fig.dpi, height / fig.dpi, forward=True)

                try:
                    if hasattr(fig, "get_constrained_layout") and fig.get_constrained_layout():
                        pass
                    else:
                        fig.tight_layout()
                except Exception:
                    pass

                canvas.draw_idle()

            self._cmp_resize_job = w.after(80, _do)

        w.bind("<Configure>", _on_resize)


            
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
            buses = self._sort_labels_natural([b for b in pv["Bus"].dropna().astype(str).unique() if b.strip()])
            conts = self._sort_conts([c for c in pv["Contingency"].dropna().astype(str).unique() if c.strip()])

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

        # Line indices contingencies (PLOT TAB ONLY: include PV End State if file exists)
        li = self._load_line_indices_for_compare()  # keep compare logic untouched
        conts: list[str] = []

        if li is not None and "Contingency" in li.columns:
            conts = [c for c in li["Contingency"].dropna().astype(str).unique().tolist() if str(c).strip()]

        # Inject PV End State ONLY for Plot tab dropdowns
        if self._pv_end_state_available() and "PV End State" not in conts:
            conts.append("PV End State")

        # Ensure Base Case is present if any line data exists
        if conts and "Base Case" not in conts:
            conts.append("Base Case")

        conts = self._sort_conts(conts) if conts else ["Base Case"]
        self.line_contingencies = ["(all)"] + conts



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
                buses = self._sort_labels_natural([b for b in g["Bus"].dropna().astype(str).unique() if b.strip()])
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
        fig = Figure(figsize=(18, 7), dpi=100)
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

        self._render_plot_figure(fig)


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
        fig = Figure(figsize=(18, 7), dpi=100)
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

        self._render_plot_figure(fig)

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
                
        order = sorted(range(len(labels)), key=lambda i: self._nat_key(labels[i]))
        df = df.iloc[order].reset_index(drop=True)
        labels = [labels[i] for i in order]

        # ---- Plotting ----
        fig = Figure(figsize=(18, 7), dpi=100, constrained_layout=True)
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

        self._render_plot_figure(fig)


        self.status_var.set(
            f"Line indices plotted | Cont={sel_cont_norm} | rows={len(df)} | src={', '.join(sources)}"
        )


def main():
    root = tk.Tk()
    app = VSAnalysisGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
