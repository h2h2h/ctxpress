"""Hatch build hook: builds the React SPA and copies it into the wheel."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from hatchling.builders.hooks.plugin.interface import BuildHookInterface

_STATIC_DIST = Path("ctxpress") / "web" / "static" / "dist"


class FrontendBuildHook(BuildHookInterface):
    PLUGIN_NAME = "frontend"

    def initialize(self, version: str, build_data: dict) -> None:
        repo = Path(self.root)
        frontend = repo / "frontend"
        target = repo / _STATIC_DIST

        if not (frontend / "node_modules").exists():
            subprocess.run(["npm", "ci"], cwd=frontend, check=True)
        subprocess.run(["npm", "run", "build"], cwd=frontend, check=True)

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(frontend / "dist", target)

    def finalize(self, version: str, build_data: dict, artifact: str) -> None:
        target = Path(self.root) / _STATIC_DIST
        if target.exists():
            shutil.rmtree(target)
