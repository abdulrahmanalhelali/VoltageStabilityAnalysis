"""
Single entry point executed inside PowerFactory.

Usage:
1) Open the project in PowerFactory.
2) Add/execute this script (`PF_RunMain.py`) from the PowerFactory GUI.
3) The script will load the external codebase (../src) and call `main.run()`.

Why a separate runner?
- Keeps the main code editable in VS Code while PowerFactory just imports it.
- Avoids mixing GUI interaction with business logic.
"""
import sys, os, importlib
import powerfactory as pf

app = pf.GetApplication()
app.ClearOutputWindow()
app.PrintPlain("PF_RunMain starting (FORCED RELOAD)...")
app.PrintPlain(f"Python executable: {sys.executable}")
app.PrintPlain(f"Python version: {sys.version}")

PROJECT_ROOT = r"X:\Visual Studio Code Projects\Python\Analysis of Voltage Stability"
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

# --- FORCE RELOAD: drop cached modules so Powerfactory does not use old values or old codes ---
to_delete = [m for m in list(sys.modules.keys()) if m == "src" or m.startswith("src.")]
for m in to_delete:
    del sys.modules[m]

# Now import fresh
from src import main as main_mod
importlib.reload(main_mod)

app.PrintPlain("Loaded main.py from: " + main_mod.__file__)

try:
    main_mod.main()
except Exception as e:
    app.PrintPlain(f"\n\n*** ERROR in main(): {type(e).__name__}: {e}")
    import traceback
    app.PrintPlain(traceback.format_exc())

