from __future__ import annotations
from typing import Any, Dict, List, Optional
from src.pf_api.extract import by_name, try_attr


def get_command(app, class_name: str, loc_name: Optional[str] = None):
    """
    Finds a command object (Com*) that already exists in the active study case.
    You create/configure it in the PF GUI once, then the script just executes it.
    """
    objs = app.GetCalcRelevantObjects(f"*.{class_name}") or []
    if loc_name:
        obj = by_name(objs, loc_name)
        if obj:
            return obj
    return objs[0] if objs else None


def execute_command(app, cmd, label: str) -> int:
    rc = int(cmd.Execute())
    app.PrintPlain(f"{label}: Execute rc={rc}")
    return rc


def get_result_file_from_cmd(cmd):
    """
    Many PF commands store their output into an ElmRes results file.
    The attribute name differs by command, so we try common ones.
    Also checks for result file in study case after command execution.
    """
    # Try direct attributes on the command object
    for key in ("pRes", "p_res", "pResOut", "p_resout", "pResult", "p_resfile", "resfile"):
        res = try_attr(cmd, [key], default=None)
        if res:
            return res
    
    # Try getting from study case (some commands create result files there)
    try:
        app = cmd.GetParent()
        while app and not hasattr(app, 'GetFromStudyCase'):
            app = app.GetParent()
        
        if app:
            # Try to find ElmRes objects created by this command
            all_res = app.GetCalcRelevantObjects("*.ElmRes") or []
            if all_res:
                # Return the most recently modified one (heuristic)
                return all_res[-1]
    except Exception:
        pass
    
    return None

def list_res_vars(app, res_file, obj):
    # ✅ ensure result is loaded
    if hasattr(app, "LoadResData"):
        app.LoadResData(res_file)
    else:
        app.ResLoadData(res_file)

    candidates = [
        "m:u", "m:phiu", "m:P", "m:Q",
        "b:m:P", "b:m:Q",
        "m:P:bus1", "m:Q:bus1", "b:m:P:bus1", "b:m:Q:bus1",
        "c:plini", "c:qlini", "c:pl", "c:ql",
        "m:pl", "m:ql",
        "m:scale", "m:lambda", "m:loading", "m:totalload",
        "m:Pscale", "m:Pload", "m:Pdem", "m:Sscale",
        "m:Qinj", "m:Qgen", "m:Qload",
        "s:scale", "s:lambda", "s:loading",
    ]

    found = []
    for v in candidates:
        try:
            idx = int(app.ResGetIndex(res_file, obj, v))
            if idx >= 0:
                found.append((v, idx))
        except Exception:
            pass
    return found

def _elmres_get(res, row: int, col: int | None = None) -> float | None:
    """Return numeric value from ElmRes.GetValue()."""
    try:
        if col is None:
            err, v = res.GetValue(row)          # default/X-axis column
        else:
            err, v = res.GetValue(row, col)     # curve column
        if err != 0:
            return None
        return float(v)
    except Exception:
        return None

def export_pv_child_points(app, child_res, bus_obj, v_var: str = "m:u") -> list[dict]:
    child_res.Load()
    n_rows = child_res.GetNumberOfRows()

    v_col = child_res.FindColumn(bus_obj, v_var)
    if v_col < 0:
        raise RuntimeError(f"PV: Cannot find column for {bus_obj.loc_name} var={v_var}")

    rows = []
    for i in range(n_rows):
        loading = _elmres_get(child_res, i, None)      # X-axis (typically 0..1)
        vpu = _elmres_get(child_res, i, v_col)
        rows.append({
            "Step": i,
            "Loading_pu": loading,
            "Voltage_pu": vpu
        })
    return rows


def export_qv_child_xy(child_res) -> list[dict]:
    """
    Export one QV child (e.g., 'Bus 5 Base Case P 0 MW') as (Q_Mvar, Voltage_pu).
    Uses units to decide which axis is which (robust across PF configs).
    """
    child_res.Load()

    n_rows = child_res.GetNumberOfRows()
    # QV children typically have exactly 1 curve column (index 0)
    x_unit = (child_res.GetUnit() or "").lower()          # unit of default/X column
    y_unit = (child_res.GetUnit(0) or "").lower()         # unit of curve col 0

    x_vals = []
    y_vals = []
    for i in range(n_rows):
        x_vals.append(_elmres_get(child_res, i, None))
        y_vals.append(_elmres_get(child_res, i, 0))

    def looks_voltage(unit: str, vals: list[float | None]) -> bool:
        if "pu" in unit or "p.u" in unit or "kv" in unit:
            return True
        vv = [v for v in vals if v is not None]
        return (len(vv) > 0) and (min(vv) > 0.0) and (max(vv) < 2.0)

    def looks_q(unit: str, vals: list[float | None]) -> bool:
        if "var" in unit:   # mvar/kvar/var
            return True
        vv = [v for v in vals if v is not None]
        return (len(vv) > 0) and (max(abs(v) for v in vv) > 2.0)

    # Decide mapping by units (then fallback by numeric range)
    x_is_v = looks_voltage(x_unit, x_vals)
    y_is_v = looks_voltage(y_unit, y_vals)
    x_is_q = looks_q(x_unit, x_vals)
    y_is_q = looks_q(y_unit, y_vals)

    rows = []
    for i in range(n_rows):
        x = x_vals[i]
        y = y_vals[i]

        if x_is_v and y_is_q:
            v_pu, q = x, y
        elif x_is_q and y_is_v:
            q, v_pu = x, y
        else:
            # numeric fallback
            if x is not None and y is not None and abs(x) < 2.0 and abs(y) >= 2.0:
                v_pu, q = x, y
            elif x is not None and y is not None and abs(y) < 2.0 and abs(x) >= 2.0:
                v_pu, q = y, x
            else:
                v_pu, q = x, y  # last resort

        rows.append({
            "Step": i,
            "Voltage_pu": v_pu if v_pu is not None else 0.0,
            "Q_Mvar": q
        })

    return rows

def _load_res(app, res) -> None:
    # PF versions differ in the load function name
    if hasattr(app, "LoadResData"):
        app.LoadResData(res)
    else:
        app.ResLoadData(res)


def export_elmres(app, res, specs):
    # Load result data (required before reading)
    if hasattr(app, "LoadResData"):
        app.LoadResData(res)
    else:
        app.ResLoadData(res)

    n_rows = res.GetNumberOfRows()

    # Pre-resolve columns once (faster + avoids repeated lookups)
    colinfo = []
    for s in specs:
        pattern = s.get("pattern")
        if not pattern:
            raise ValueError(f"export spec missing 'pattern': {s}")

        objs = app.GetCalcRelevantObjects(pattern) or []
        obj = by_name(objs, s.get("name"))
        if not obj:
            # Skip silently or raise, your choice
            continue

        var = s.get("var")
        col = s.get("col")
        if not var or not col:
            raise ValueError(f"export spec missing 'var' or 'col': {s}")

        idx = app.ResGetIndex(res, obj, var)
        colinfo.append((s, idx))

    def split_cell(v):
        if isinstance(v, (list, tuple)) and len(v) == 2:
            return v[0], v[1]   # (x/scale, y/value)
        return None, v

    out = []
    for r in range(n_rows):
        row = {}
        for s, idx in colinfo:
            cell = res.GetValue(r, idx)   # row, column
            x, y = split_cell(cell)

            scale_col = s.get("scale_col")
            if x is not None and scale_col:
                row[scale_col] = x

            row[s["col"]] = y
        out.append(row)

    return out




def export_pf_plot_as_image(app, output_path: str, plot_name: str = None) -> bool:
    """
    Export PowerFactory plot window to PNG file.
    
    Args:
        app: PowerFactory application object
        output_path: Full path for output PNG file (e.g., 'C:/temp/pv_plot.png')
        plot_name: Optional plot name to find specific plot (e.g., 'PV Curves')
    
    Returns:
        True if export successful, False otherwise
    """
    try:
        # Find plot objects (SetPlot, GrpPage, VisPlot)
        plot_objs = app.GetCalcRelevantObjects("*.SetPlot") or []
        
        if not plot_objs:
            # Try VisPlot (older PF versions)
            plot_objs = app.GetCalcRelevantObjects("*.VisPlot") or []
        
        if not plot_objs:
            # Try GrpPage (plot pages)
            plot_objs = app.GetCalcRelevantObjects("*.GrpPage") or []
        
        if not plot_objs:
            app.PrintPlain("No plot objects found to export")
            return False
        
        # If plot_name specified, find matching plot
        target_plot = None
        if plot_name:
            for plt in plot_objs:
                if hasattr(plt, 'loc_name') and plot_name.lower() in plt.loc_name.lower():
                    target_plot = plt
                    break
        
        # If not found by name, use most recent plot (last in list)
        if not target_plot:
            target_plot = plot_objs[-1]
        
        app.PrintPlain(f"Exporting plot: {target_plot.loc_name} -> {output_path}")
        
        # Show the plot first (make it the active graphics board)
        if hasattr(target_plot, 'Show'):
            target_plot.Show()
        
        # Try different export methods depending on PF version
        export_success = False
        
        # Method 1: Direct Export method (newer PF versions)
        if hasattr(target_plot, 'Export'):
            try:
                rc = target_plot.Export(output_path, 'png')
                if rc == 0:
                    export_success = True
            except Exception as e:
                app.PrintPlain(f"Export method failed: {e}")
        
        # Method 2: WriteWMF (older versions, creates vector graphic)
        if not export_success and hasattr(target_plot, 'WriteWMF'):
            try:
                wmf_path = output_path.replace('.png', '.wmf')
                rc = target_plot.WriteWMF(wmf_path)
                if rc == 0:
                    app.PrintPlain(f"Plot exported as WMF: {wmf_path}")
                    export_success = True
            except Exception as e:
                app.PrintPlain(f"WriteWMF method failed: {e}")
        
        # Method 3: Global app export (alternative)
        if not export_success and hasattr(app, 'WriteWMF'):
            try:
                wmf_path = output_path.replace('.png', '.wmf')
                rc = app.WriteWMF(wmf_path, target_plot)
                if rc == 0:
                    export_success = True
            except Exception as e:
                app.PrintPlain(f"App WriteWMF method failed: {e}")
        
        if not export_success:
            app.PrintPlain("No supported export method found (Export/WriteWMF)")
        
        return export_success
            
    except Exception as e:
        app.PrintPlain(f"Error exporting plot: {e}")
        import traceback
        app.PrintPlain(traceback.format_exc())
        return False


def create_and_show_plot(app, result_file, plot_type="pv"):
    """
    Programmatically create a plot from result file if PowerFactory didn't auto-create one.
    
    Args:
        app: PowerFactory application object
        result_file: ElmRes result file object
        plot_type: "pv" or "qv"
    
    Returns:
        SetPlot object or None
    """
    try:
        # Get active project
        prj = app.GetActiveProject()
        if not prj:
            app.PrintPlain("No active project found")
            return None
        
        # Try multiple folder patterns for graphics boards
        board_folder = None
        folder_patterns = ["*.IntGrfnet", "Graphic Boards", "Graphics", "*.SetFold"]
        
        for pattern in folder_patterns:
            folders = prj.GetContents(pattern)
            if folders:
                board_folder = folders[0]
                app.PrintPlain(f"Found graphics folder: {board_folder.loc_name}")
                break
        
        # If no folder found, try to create one
        if not board_folder:
            app.PrintPlain("Creating new graphics board folder...")
            board_folder = prj.CreateObject("IntGrfnet", "Graphic Boards")
            if not board_folder:
                app.PrintPlain("Could not create graphics board folder")
                return None
        
        # Create new plot page
        plot_name = f"{plot_type.upper()} Curves Plot"
        plot_page = board_folder.CreateObject("GrpPage", plot_name)
        
        if not plot_page:
            app.PrintPlain("Could not create plot page")
            return None
        
        # Create plot object (try both VisPlot and SetPlot)
        plot_obj = plot_page.CreateObject("VisPlot", f"{plot_type.upper()} Plot")
        
        if not plot_obj:
            plot_obj = plot_page.CreateObject("SetPlot", f"{plot_type.upper()} Plot")
        
        if not plot_obj:
            app.PrintPlain("Could not create plot object")
            return None
        
        # Link result file to plot
        if hasattr(plot_obj, 'SetResFile'):
            plot_obj.SetResFile(result_file)
        elif hasattr(plot_obj, 'pResult'):
            plot_obj.pResult = result_file
        
        # Show the plot
        if hasattr(plot_page, 'Show'):
            plot_page.Show()
        
        app.PrintPlain(f"Created plot: {plot_name}")
        return plot_page
        
    except Exception as e:
        app.PrintPlain(f"Error creating plot: {e}")
        import traceback
        app.PrintPlain(traceback.format_exc())
        return None


def configure_command_for_plot_output(app, cmd, cmd_name="Command"):
    """
    Configure PV/QV command to automatically create and show plot.
    
    Args:
        app: PowerFactory application object
        cmd: Command object (ComPvcurves or ComQvcurves)
        cmd_name: Name for logging
    """
    try:
        # Check for plot-related attributes and enable them
        plot_attrs = []
        
        # Common attribute names for plot output in PF commands
        attr_names = [
            'iopt_show', 'i_show', 'show_plot', 'ShowPlot',
            'iopt_plot', 'plot', 'CreatePlot', 'create_plot',
            'iopt_vis', 'vis'
        ]
        
        for attr in attr_names:
            if hasattr(cmd, attr):
                try:
                    # Try to set to 1 (enable)
                    cmd.SetAttribute(attr, 1)
                    plot_attrs.append(attr)
                except:
                    pass
        
        if plot_attrs:
            app.PrintPlain(f"Enabled plot output for {cmd_name}: {', '.join(plot_attrs)}")
        else:
            app.PrintPlain(f"No plot configuration attributes found for {cmd_name}")
            
    except Exception as e:
        app.PrintPlain(f"Error configuring plot output: {e}")
