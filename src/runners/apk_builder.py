from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


@dataclass
class APKBuildResult:
    success: bool
    apk_path: Optional[Path]
    build_log: str
    error: str = ""


class APKBuilder:
    """Builds the Android APK from the Capacitor project in the worktree."""

    def __init__(self, worktree_path: Path) -> None:
        self._worktree = worktree_path

    def build(self) -> APKBuildResult:
        # Step 1: ng build
        ng_result = subprocess.run(
            ["npx", "ng", "build"],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=300,
        )
        if ng_result.returncode != 0:
            return APKBuildResult(
                success=False,
                apk_path=None,
                build_log=ng_result.stdout + ng_result.stderr,
                error="ng build failed",
            )

        # Step 2: cap sync
        cap_result = subprocess.run(
            ["npx", "cap", "sync", "android"],
            cwd=str(self._worktree),
            capture_output=True,
            text=True,
            timeout=120,
        )
        if cap_result.returncode != 0:
            return APKBuildResult(
                success=False,
                apk_path=None,
                build_log=cap_result.stdout + cap_result.stderr,
                error="cap sync failed",
            )

        # Step 3: gradlew assembleDebug
        android_dir = self._worktree / "android"
        gradlew = android_dir / "gradlew"
        if not gradlew.exists():
            return APKBuildResult(
                success=False,
                apk_path=None,
                build_log="",
                error=f"gradlew not found at {gradlew}",
            )

        gradle_result = subprocess.run(
            [str(gradlew), "assembleDebug"],
            cwd=str(android_dir),
            capture_output=True,
            text=True,
            timeout=600,
        )
        build_log = gradle_result.stdout + gradle_result.stderr

        if gradle_result.returncode != 0:
            return APKBuildResult(
                success=False,
                apk_path=None,
                build_log=build_log,
                error="Gradle build failed",
            )

        # Find the built APK
        apk_candidates = list(android_dir.rglob("*.apk"))
        debug_apks = [a for a in apk_candidates if "debug" in a.name.lower()]
        apk_path = debug_apks[0] if debug_apks else (apk_candidates[0] if apk_candidates else None)

        return APKBuildResult(
            success=True,
            apk_path=apk_path,
            build_log=build_log,
        )
