"""
Top-level package for the external (VS Code-managed) PowerFactory scripts.

Keeping `src` as a package makes imports predictable when executed from
PowerFactory via `pf_runner/PF_RunMain.py`.
"""

__all__ = ["pf_api", "studies", "metrics", "reporting"]