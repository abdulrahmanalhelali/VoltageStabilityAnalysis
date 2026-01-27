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

# Add project root to path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))


class VSAnalysisGUI:
    def __init__(self, root):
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

        # Create tabs (order matters: plots tab defines scenario widgets)
        self.create_config_tab()
        self.create_results_tab()
        self.create_plots_tab()

        # Status bar
        self.status_var = tk.StringVar(value="Ready")
        status_bar = ttk.Label(root, textvariable=self.status_var, relief=tk.SUNKEN, anchor=tk.W)
        status_bar.pack(side=tk.BOTTOM, fill=tk.X)

        # Auto-populate selections on startup (non-blocking)
        self.root.after(50, self.autoload_selections_on_startup)

    # -------------------- Startup Auto-load --------------------

    def _load_values_from_csv(self, filename: str, preferred_cols: list[str]) -> list[str]:
        out_dir = self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")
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


    def autoload_selections_on_startup(self):
        # 1) study cases from PF (if available)
        try:
            self.load_study_cases_from_pf()
        except Exception:
            pass

        # 2) scenarios from CSVs (works without PF)
        # PV: prefer Bus column if exporter wrote it, else fallback to Scenario
        pv_vals = self._load_values_from_csv("pv_results.csv", ["Bus", "Scenario"])

        # QV: you may or may not have Bus column; keep Scenario fallback
        qv_vals = self._load_values_from_csv("qv_results.csv", ["Bus", "Scenario"])


        self.pv_scenarios = ["(all)"] + pv_vals if pv_vals else ["(all)"]
        self.qv_scenarios = ["(all)"] + qv_vals if qv_vals else ["(all)"]

        self._refresh_scenario_dropdown()

    # -------------------- Config I/O --------------------

    def load_config(self):
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f)
        except Exception as e:
            messagebox.showerror("Config Error", f"Failed to load config:\n{e}")
            return {}

    def save_config(self):
        try:
            with open(self.config_path, "w", encoding="utf-8") as f:
                yaml.dump(self.config, f, default_flow_style=False, sort_keys=False)
            self.status_var.set("Configuration saved")
            messagebox.showinfo("Success", "Configuration saved successfully!")
        except Exception as e:
            messagebox.showerror("Save Error", f"Failed to save config:\n{e}")

    # ==================== Configuration Tab ====================

    def create_config_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="⚙️ Configuration")

        canvas = tk.Canvas(tab)
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=canvas.yview)
        scrollable_frame = ttk.Frame(canvas)

        scrollable_frame.bind(
            "<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all"))
        )

        canvas.create_window((0, 0), window=scrollable_frame, anchor="nw")
        canvas.configure(yscrollcommand=scrollbar.set)

        general_frame = ttk.LabelFrame(scrollable_frame, text="General Settings", padding=10)
        general_frame.grid(row=0, column=0, sticky="ew", padx=10, pady=5)

        self.case_index_var = tk.StringVar(value=str(self.config.get("base_study_case_index", 0)))
        ttk.Label(general_frame, text="Study Case:").grid(row=0, column=0, sticky="w", pady=5)

        self.study_case_var = tk.StringVar(value="Index 0 (Default)")
        self.study_case_combo = ttk.Combobox(general_frame, textvariable=self.study_case_var, width=35, state="readonly")
        self.study_case_combo.grid(row=0, column=1, sticky="w", pady=5)
        self.study_case_combo["values"] = ["Index 0 (Default)"]
        self.study_case_combo.bind("<<ComboboxSelected>>", self.on_study_case_selected)

        ttk.Label(general_frame, text="Output Folder:").grid(row=1, column=0, sticky="w", pady=5)
        self.output_folder_var = tk.StringVar(value=self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out"))
        folder_frame = ttk.Frame(general_frame)
        folder_frame.grid(row=1, column=1, sticky="ew", pady=5)
        ttk.Entry(folder_frame, textvariable=self.output_folder_var, width=40).pack(side=tk.LEFT, padx=(0, 5))
        ttk.Button(folder_frame, text="Browse...", command=self.browse_output_folder).pack(side=tk.LEFT)

        line_frame = ttk.LabelFrame(scrollable_frame, text="Line Stability Indices", padding=10)
        line_frame.grid(row=1, column=0, sticky="ew", padx=10, pady=5)

        self.line_enabled_var = tk.BooleanVar(value=self.config.get("line_indices", {}).get("enabled", True))
        ttk.Checkbutton(
            line_frame,
            text="Enable line indices calculation (FVSI, LQP, NLSI)",
            variable=self.line_enabled_var
        ).grid(row=0, column=0, sticky="w", pady=5)

        pv_frame = ttk.LabelFrame(scrollable_frame, text="PV Curves (ComPvcurves)", padding=10)
        pv_frame.grid(row=2, column=0, sticky="ew", padx=10, pady=5)

        pv_cfg = self.config.get("pf_commands", {}).get("pv", {})
        self.pv_enabled_var = tk.BooleanVar(value=pv_cfg.get("enabled", True))
        ttk.Checkbutton(pv_frame, text="Enable PV Curves", variable=self.pv_enabled_var).grid(row=0, column=0, sticky="w", pady=5)

        ttk.Label(pv_frame, text="Command Name:").grid(row=1, column=0, sticky="w", pady=5)
        self.pv_name_var = tk.StringVar(value=pv_cfg.get("name", "PV Curves Calculation"))
        ttk.Entry(pv_frame, textvariable=self.pv_name_var, width=40).grid(row=1, column=1, sticky="w", pady=5)

        qv_frame = ttk.LabelFrame(scrollable_frame, text="QV Curves (ComQvcurves)", padding=10)
        qv_frame.grid(row=3, column=0, sticky="ew", padx=10, pady=5)

        qv_cfg = self.config.get("pf_commands", {}).get("qv", {})
        self.qv_enabled_var = tk.BooleanVar(value=qv_cfg.get("enabled", True))
        ttk.Checkbutton(qv_frame, text="Enable QV Curves", variable=self.qv_enabled_var).grid(row=0, column=0, sticky="w", pady=5)

        ttk.Label(qv_frame, text="Command Name:").grid(row=1, column=0, sticky="w", pady=5)
        self.qv_name_var = tk.StringVar(value=qv_cfg.get("name", "QV Curves Calculation"))
        ttk.Entry(qv_frame, textvariable=self.qv_name_var, width=40).grid(row=1, column=1, sticky="w", pady=5)

        button_frame = ttk.Frame(scrollable_frame)
        button_frame.grid(row=4, column=0, pady=20)
        ttk.Button(button_frame, text="💾 Save Configuration", command=self.save_config_from_gui).pack()

        canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def browse_output_folder(self):
        folder = filedialog.askdirectory(initialdir=self.output_folder_var.get())
        if folder:
            self.output_folder_var.set(folder.replace("\\", "/"))

    def save_config_from_gui(self):
        try:
            self.config["base_study_case_index"] = int(self.case_index_var.get())
        except Exception:
            self.config["base_study_case_index"] = 0

        self.config["output"] = {"folder": self.output_folder_var.get()}
        self.config["line_indices"] = {"enabled": self.line_enabled_var.get()}

        if "pf_commands" not in self.config:
            self.config["pf_commands"] = {}

        self.config["pf_commands"]["pv"] = {
            "enabled": self.pv_enabled_var.get(),
            "name": self.pv_name_var.get(),
            "export_specs": self.config.get("pf_commands", {}).get("pv", {}).get("export_specs", []),
        }
        self.config["pf_commands"]["qv"] = {
            "enabled": self.qv_enabled_var.get(),
            "name": self.qv_name_var.get(),
            "export_specs": self.config.get("pf_commands", {}).get("qv", {}).get("export_specs", []),
        }

        self.save_config()

    def load_study_cases_from_pf(self):
        try:
            from src.pf_api.connect import get_app
            from src.pf_api.study_case import get_study_cases
        except Exception:
            self.study_case_names = []
            self.study_case_combo["values"] = ["Index 0 (Default)"]
            self.study_case_var.set("Index 0 (Default)")
            self.case_index_var.set(str(self.config.get("base_study_case_index", 0)))
            self.status_var.set("PowerFactory not available; using configured index")
            return

        try:
            app = get_app()
            cases = get_study_cases(app) or []
            names = [sc.loc_name for sc in cases]
        except Exception as e:
            self.study_case_names = []
            self.study_case_combo["values"] = ["Index 0 (Default)"]
            self.study_case_var.set("Index 0 (Default)")
            self.status_var.set(f"Could not read study cases from PF: {e}")
            return

        if not names:
            self.study_case_names = []
            self.study_case_combo["values"] = ["Index 0 (Default)"]
            self.study_case_var.set("Index 0 (Default)")
            self.case_index_var.set("0")
            self.status_var.set("No study cases found; defaulting to index 0")
            return

        self.study_case_names = names
        self.study_case_combo["values"] = names

        try:
            cur_idx = int(self.config.get("base_study_case_index", 0))
        except Exception:
            cur_idx = 0

        if 0 <= cur_idx < len(names):
            self.study_case_var.set(names[cur_idx])
            self.case_index_var.set(str(cur_idx))
        else:
            self.study_case_var.set(names[0])
            self.case_index_var.set("0")

        self.status_var.set(f"Loaded {len(names)} study cases from PowerFactory")

    def on_study_case_selected(self, event=None):
        name = self.study_case_var.get()
        if self.study_case_names:
            try:
                idx = self.study_case_names.index(name)
                self.case_index_var.set(str(idx))
                self.status_var.set(f"Selected study case: {name} (index {idx})")
                return
            except ValueError:
                pass

        # fallback parse
        if name.lower().startswith("index "):
            try:
                num = int(name.split()[1])
            except Exception:
                num = 0
        else:
            try:
                num = int(name)
            except Exception:
                num = 0

        self.case_index_var.set(str(num))
        self.status_var.set(f"Selected study case index {num}")

    # ==================== Results Tab ====================

    def create_results_tab(self):
        tab = ttk.Frame(self.notebook)
        self.notebook.add(tab, text="📊 Results")

        control_frame = ttk.Frame(tab)
        control_frame.pack(fill=tk.X, padx=10, pady=10)

        ttk.Label(control_frame, text="Load Results:").pack(side=tk.LEFT, padx=5)
        ttk.Button(control_frame, text="Line Indices", command=lambda: self.load_results("line")).pack(side=tk.LEFT, padx=5)
        ttk.Button(control_frame, text="PV Results", command=lambda: self.load_results("pv")).pack(side=tk.LEFT, padx=5)
        ttk.Button(control_frame, text="QV Results", command=lambda: self.load_results("qv")).pack(side=tk.LEFT, padx=5)

        results_frame = ttk.Frame(tab)
        results_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=10)

        self.results_tree = ttk.Treeview(results_frame, show="headings")
        vsb = ttk.Scrollbar(results_frame, orient="vertical", command=self.results_tree.yview)
        hsb = ttk.Scrollbar(results_frame, orient="horizontal", command=self.results_tree.xview)
        self.results_tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.results_tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        results_frame.grid_rowconfigure(0, weight=1)
        results_frame.grid_columnconfigure(0, weight=1)

    def load_results(self, result_type):
        output_folder = self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")
        file_map = {"line": "line_indices.csv", "pv": "pv_results.csv", "qv": "qv_results.csv"}
        filepath = Path(output_folder) / file_map.get(result_type, "")

        if not filepath.exists():
            messagebox.showwarning("File Not Found", f"Results file not found:\n{filepath}\n\nRun the analysis first.")
            return

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                rows = list(reader)
            if not rows:
                messagebox.showinfo("No Data", "Results file is empty")
                return

            self.results_tree.delete(*self.results_tree.get_children())

            columns = list(rows[0].keys())
            self.results_tree["columns"] = columns
            for col in columns:
                self.results_tree.heading(col, text=col)
                self.results_tree.column(col, width=120)

            for row in rows:
                self.results_tree.insert("", tk.END, values=[row.get(col, "") for col in columns])

            self.status_var.set(f"Loaded {len(rows)} rows from {file_map[result_type]}")
        except Exception as e:
            messagebox.showerror("Load Error", f"Failed to load results:\n{e}")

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
        ttk.Combobox(
            control_frame,
            textvariable=self.contingency_var,
            values=["Base Case", "Line 1 Out", "Line 2 Out"],
            width=30
        ).grid(row=1, column=1, sticky="w", padx=5, pady=5)

        ttk.Label(control_frame, text="Scenario:").grid(row=2, column=0, sticky="w", padx=5, pady=5)
        self.scenario_var = tk.StringVar(value="(all)")
        self.scenario_combo = ttk.Combobox(control_frame, textvariable=self.scenario_var, width=30, state="readonly")
        self.scenario_combo.grid(row=2, column=1, sticky="w", padx=5, pady=5)
        self.scenario_combo["values"] = ["(all)"]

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

        # Update scenario dropdown when plot type changes
        self.plot_type_var.trace_add("write", lambda *_: self._refresh_scenario_dropdown())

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

    # -------------------- PV Plot --------------------

    def plot_pv_curves(self):
        output_folder = self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")
        filepath = Path(output_folder) / "pv_results.csv"
        if not filepath.exists():
            raise FileNotFoundError(f"PV results not found at {filepath}\nRun PV analysis first.")

        df = pd.read_csv(filepath)

        # Grouping: prefer Bus if present (multi-bus PV export)
        group_col = "Bus" if "Bus" in df.columns else ("Scenario" if "Scenario" in df.columns else None)
        if group_col is None:
            raise ValueError(f"PV file has no 'Bus' or 'Scenario' column. Found: {df.columns.tolist()}")

        # Scenario dropdown now represents buses (if Bus exists)
        sel_val = self.scenario_var.get()
        if sel_val and sel_val != "(all)":
            sel = str(sel_val).strip().casefold()
            df = df[df[group_col].astype(str).map(lambda s: str(s).strip().casefold()) == sel]
            
        if df.empty:
            raise ValueError(
                f"No PV rows match selected '{sel_val}' in column '{group_col}'. "
                f"Available values: {sorted(pd.Series(df[group_col]).dropna().astype(str).unique().tolist())[:20]}"
            )

        self.clear_plot_area()

        fig = Figure(figsize=(10, 6), dpi=100)
        ax = fig.add_subplot(111)

        # X axis: prefer real Power_MW if present; else Loading_pu
        if "Power_MW" in df.columns:
            x_col = "Power_MW"
        elif "Loading_pu" in df.columns:
            x_col = "Loading_pu"
        else:
            x_col = next((c for c in df.columns if "power" in c.lower() and "mw" in c.lower()), None) \
                or next((c for c in df.columns if "loading" in c.lower()), None)

        voltage_col = "Voltage_pu" if "Voltage_pu" in df.columns else next((c for c in df.columns if "volt" in c.lower()), None)
        if not x_col or not voltage_col:
            raise ValueError(f"Need X and Voltage columns. Found: {df.columns.tolist()}")

        df[x_col] = self._clean_numeric_series(df[x_col])
        df[voltage_col] = self._clean_numeric_series(df[voltage_col])
        df = df.dropna(subset=[x_col, voltage_col])
        if df.empty:
            raise ValueError("PV data empty after cleaning. Check pv_results.csv formatting.")

        # If it says MW but looks like kW, fix it (safe)
        is_mw = (x_col == "Power_MW") or ("mw" in x_col.lower())
        if is_mw and df[x_col].max() > 20000:
            df[x_col] = df[x_col] / 1000.0

        step_col = next((c for c in df.columns if c.lower() in ["step", "index", "n", "point", "iteration"]), None)

        # Plot one curve per Bus (or Scenario fallback)
        for key in df[group_col].dropna().astype(str).unique():
            data = df[df[group_col].astype(str) == key].copy()
            data = data.sort_values(step_col) if step_col else data.sort_values(x_col)
            if len(data) < 2:
                continue
            step = max(1, len(data) // 150)
            sampled = data.iloc[::step].copy()
            ax.plot(sampled[x_col], sampled[voltage_col], linewidth=2.0, label=str(key).strip(), linestyle="-")

        ax.legend(loc="best", fontsize=9, framealpha=0.9)
        ax.set_xlabel("Power (MW)" if is_mw else "Loading (pu)", fontsize=11)
        ax.set_ylabel("Voltage (pu)", fontsize=11)
        ax.set_title("PV Curves (V vs P)" if is_mw else "PV Curves (V vs Loading)", fontsize=13, fontweight="bold")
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
        self.status_var.set(f"PV curves plotted from {len(df)} points")



    # -------------------- QV Plot (FIXED: removed qv_bus_combo/var references) --------------------

    def plot_qv_curves(self):
        output_folder = self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")
        filepath = Path(output_folder) / "qv_results.csv"
        if not filepath.exists():
            raise FileNotFoundError(f"QV results not found at {filepath}\nRun QV analysis first.")

        df = pd.read_csv(filepath)

        # Apply scenario filter (if present)
        sel_val = self.scenario_var.get()
        if "Scenario" in df.columns and sel_val and sel_val != "(all)":
            df = df[df["Scenario"].astype(str) == sel_val]

        self.clear_plot_area()

        fig = Figure(figsize=(10, 6), dpi=100)
        ax = fig.add_subplot(111)
        
        voltage_col = "Voltage_pu"
        q_col = "Q_Mvar"
        if voltage_col not in df.columns or q_col not in df.columns:
            q_col = "Q_Mvar" if "Q_Mvar" in df.columns else next(
                (c for c in df.columns if c.lower().startswith("q") and "var" in c.lower()),
                None
            )
            voltage_col = next((c for c in df.columns if "voltage" in c.lower() or c.lower() == "voltage_pu"), None)
            if not q_col or not voltage_col:
                raise ValueError(f"Need Q and Voltage columns. Found: {df.columns.tolist()}")
        

        df[q_col] = self._clean_numeric_series(df[q_col])
        df[voltage_col] = self._clean_numeric_series(df[voltage_col])
        df = df.dropna(subset=[q_col, voltage_col])
        if df.empty:
            raise ValueError("QV data empty after cleaning. Check qv_results.csv formatting.")
        """
        if df[q_col].max() < 5:
            df[q_col] = df[q_col] * 1000.0
        if df[voltage_col].max() <= 0.2:
            df[voltage_col] = df[voltage_col] * 10.0
        """
        step_col = next((c for c in df.columns if c.lower() in ["step", "index", "n", "point", "iteration"]), None)

        if "Scenario" in df.columns:
            for scenario in df["Scenario"].dropna().unique():
                data = df[df["Scenario"] == scenario].copy()
                if step_col:
                    data = data.sort_values(step_col)
                if len(data) < 2:
                    continue
                step = max(1, len(data) // 150)
                sampled = data.iloc[::step].copy()
                ax.plot(sampled[voltage_col], sampled[q_col], linewidth=2.0, label=str(scenario).strip(), linestyle='-')
            ax.legend(loc='best', fontsize=8, framealpha=0.9, ncol=2)
        else:
            data = df.sort_values(step_col) if step_col else df
            step = max(1, len(data) // 150)
            sampled = data.iloc[::step].copy()
            ax.plot(sampled[voltage_col], sampled[q_col], linewidth=2.0, linestyle='-')

        ax.set_xlabel("Voltage (pu)", fontsize=11)
        ax.set_ylabel("Q (MVAr)", fontsize=11)
        ax.set_title("QV Curves (Q vs V)", fontsize=13, fontweight="bold")
        ax.grid(True, alpha=0.3, linestyle='-', linewidth=0.5)
        ax.xaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
        ax.ticklabel_format(style='plain', axis='both')
        fig.tight_layout()

        canvas = FigureCanvasTkAgg(fig, master=self.plot_canvas_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.current_toolbar = NavigationToolbar2Tk(canvas, self.plot_canvas_frame)
        self.current_toolbar.update()
        self.current_plot_widget = canvas.get_tk_widget()
        self.status_var.set(f"QV curves plotted from {len(df)} points")

    # -------------------- Line Indices Plot (unchanged) --------------------

    def plot_line_indices(self):
        output_folder = self.config.get("output", {}).get("folder", "C:/temp/pf_vsi_out")
        filepath = Path(output_folder) / "line_indices.csv"
        if not filepath.exists():
            raise FileNotFoundError(f"Line indices not found at {filepath}\nRun line indices calculation first.")

        df = pd.read_csv(filepath)
        self.clear_plot_area()

        fig = Figure(figsize=(16, 6), dpi=100, constrained_layout=True)
        index_cols = [col for col in df.columns if col.upper() in ['FVSI', 'LQP', 'NLSI', 'VSI', 'VCPI']]
        if not index_cols:
            raise ValueError("No stability index columns found in data")

        n_cols = len(index_cols)
        n_rows = 1

        for i, idx_col in enumerate(index_cols, 1):
            ax = fig.add_subplot(n_rows, n_cols, i)
            lines = df['line_name'] if 'line_name' in df.columns else df.index
            values = df[idx_col]

            colors = ['green' if v < 0.5 else 'orange' if v < 0.8 else 'red' for v in values]
            ax.bar(range(len(values)), values, color=colors, alpha=0.7)

            ax.set_xlabel('Line Index', fontsize=10)
            ax.set_ylabel(idx_col, fontsize=10)
            ax.set_title(f'{idx_col} Distribution', fontsize=11, fontweight='bold')
            ax.axhline(y=1.0, color='r', linestyle='--', alpha=0.5, label='Critical')
            ax.axhline(y=0.5, color='orange', linestyle='--', alpha=0.3, label='Warning')
            ax.grid(True, alpha=0.2, axis='y')
            ax.legend(fontsize=8)

            if 'line_name' in df.columns:
                ax.set_xticks(range(len(lines)))
                ax.set_xticklabels(lines, rotation=45, ha='right', fontsize=8)
                ax.tick_params(axis="x", labelsize=8)
                ax.tick_params(axis="y", labelsize=8)

        canvas = FigureCanvasTkAgg(fig, master=self.plot_canvas_frame)
        canvas.draw()
        canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True)

        self.current_toolbar = NavigationToolbar2Tk(canvas, self.plot_canvas_frame)
        self.current_toolbar.update()
        self.current_plot_widget = canvas.get_tk_widget()
        self.status_var.set(f"Line indices plotted ({len(df)} lines, {len(index_cols)} indices)")


def main():
    root = tk.Tk()
    app = VSAnalysisGUI(root)
    root.mainloop()


if __name__ == "__main__":
    main()
