# Quick Start (Supervisor)

This document explains the minimum steps to run the project end-to-end.

## 1) What this project does

- Runs voltage-stability analysis in DIgSILENT PowerFactory.
- Exports result CSV files to a configured output folder.
- Opens a local Python GUI to view tables and plots from those CSV files.

## 2) Prerequisites

- DIgSILENT PowerFactory installed and licensed.
- Python 3.10+ recommended.
- Access to this project folder.

## 3) One-time Python setup (VS Code terminal)

From project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install pyyaml pandas numpy matplotlib
```

## 4) Confirm configuration

Edit `config/case.yaml` and check at least:

- `base_study_case_index` (usually `0`)
- `output.folder` (where CSV files are written)
- `pf_commands.pv.enabled` and `pf_commands.qv.enabled` are set as needed

## 5) Run analysis in PowerFactory

1. Open your project in PowerFactory.
2. Ensure there is at least one study case.
3. In PowerFactory, execute script:
   - `pf_runner/PF_RunMain.py`

Notes:
- This script calls `src/main.py`.
- It creates/uses a working study case named `<BaseStudyCase>_AUTO`.
- If needed, edit `PROJECT_ROOT` inside `pf_runner/PF_RunMain.py` to match the local folder path.

## 6) Expected output files

In the folder defined by `output.folder` (in `config/case.yaml`), typical files include:

- `line_indices.csv`
- `line_indices_pv_end_state.csv`
- `pv_results.csv`
- `qv_results.csv`
- `vsm_results.csv`
- `vqvi_results.csv`

## 7) Open the GUI

From VS Code terminal (project root):

```powershell
.\.venv\Scripts\Activate.ps1
python gui_app.py
```

The GUI reads CSV results from the configured output folder.

## 8) Most common startup issues

- **PowerFactory script fails immediately**: verify `PROJECT_ROOT` in `pf_runner/PF_RunMain.py` points to this project location.
- **Object/Bus not found**: update bus names in `config/case.yaml` `export_specs` to exact PowerFactory names.
- **No CSV output**: confirm `output.folder` is writable and not locked by Excel.
- **GUI opens but shows no data**: confirm analysis was run first and CSV files exist in output folder.
- **QV/PV runs but no result CSV is created**: run the PV or QV study once manually in PowerFactory (with required buses selected), then run `pf_runner/PF_RunMain.py` again. This can initialize the starting result data needed for export.

## 9) Minimal run order

1. Configure `config/case.yaml`.
2. Run `pf_runner/PF_RunMain.py` in PowerFactory.
3. Run `python gui_app.py` in VS Code terminal.
