"""
PowerFactory API boundary.

Only modules in this package should touch PowerFactory objects directly.
Everything else should consume plain Python data (dicts/lists/numbers).
"""

from .connect import get_app, clear, log  # noqa: F401
from .study_case import get_study_cases  # noqa: F401
from .commands import get_ldf, list_commands, get_command_by_class, get_command_by_loc_name  # noqa: F401
from .scenarios import create_scenario, activate_scenario, delete_scenario  # noqa: F401
from .extract import by_name, get_attr  # noqa: F401
from .results import snapshot_result_objects, diff_snapshots  # noqa: F401

__all__ = [
    "get_app",
    "clear",
    "log",
    "get_study_cases",
    "activate_study_case",
    "clone_study_case",
    "get_ldf",
    "create_scenario",
    "activate_scenario",
    "delete_scenario",
    "by_name",
    "get_attr",
    "list_commands",
    "get_command_by_class",
    "get_command_by_loc_name",
    "snapshot_result_objects",
    "diff_snapshots",
    
]