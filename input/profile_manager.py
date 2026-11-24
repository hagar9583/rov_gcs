import json
import os
from pathlib import Path
from typing import Any

from core.interfaces import IEventBus


class ProfileManager:
    """Manages controller mapping profiles with automatic matching and live reload (R8)."""

    def __init__(self, event_bus: IEventBus, profiles_dir: str = "profiles"):
        self.bus = event_bus
        project_root = Path(__file__).resolve().parent.parent
        self.profiles_dir = project_root / profiles_dir
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

        self._profiles: dict[Path, dict[str, Any]] = {}
        self._active_file: Path | None = None
        self._active_profile: dict[str, Any] = {}
        self._last_mtime: float = 0.0
        self._current_controller_name: str = ""

        self.load_all_profiles()

    def load_all_profiles(self) -> None:
        self._profiles.clear()
        for file_path in self.profiles_dir.glob("*.json"):
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    self._profiles[file_path] = json.load(f)
            except (json.JSONDecodeError, OSError) as err:
                self.bus.publish(
                    "PROFILE_ERROR", {"file": str(file_path), "error": str(err)}
                )

    def select_profile_for_controller(self, controller_name: str) -> dict[str, Any]:
        self._current_controller_name = controller_name
        self.load_all_profiles()

        chosen_file: Path | None = None
        default_file: Path | None = None

        for path, data in self._profiles.items():
            match_key = data.get("controller_match", "").lower()
            if match_key == "default":
                default_file = path
            elif match_key and match_key in controller_name.lower():
                chosen_file = path
                break

        # If unrecognized controller, auto-generate a starter profile from default.json
        if not chosen_file and default_file and default_file in self._profiles:
            safe_filename = (
                "".join(c if c.isalnum() else "_" for c in controller_name.lower()).strip("_")
                + ".json"
            )
            new_profile = dict(self._profiles[default_file])
            new_profile["profile_name"] = f"{controller_name} Profile"
            new_profile["controller_match"] = controller_name
            chosen_file = self.save_profile(safe_filename, new_profile)

        target_file = chosen_file or default_file
        if target_file and target_file in self._profiles:
            self._active_file = target_file
            self._active_profile = self._profiles[target_file]
            self._last_mtime = os.path.getmtime(target_file)
        else:
            self._active_file = None
            self._active_profile = {
                "profile_name": "Fallback Empty",
                "axes": {},
                "buttons": {},
                "hats": {},
            }

        self.bus.publish(
            "PROFILE_LOADED",
            {
                "profile_name": self._active_profile.get("profile_name", "Unknown"),
                "controller": controller_name,
                "deadzone": self._active_profile.get("deadzone", 0.1),
            },
        )
        return self._active_profile

    def check_live_reload(self) -> dict[str, Any] | None:
        if not self._active_file or not self._active_file.exists():
            return None

        try:
            current_mtime = os.path.getmtime(self._active_file)
            if current_mtime > self._last_mtime:
                with open(self._active_file, "r", encoding="utf-8") as f:
                    self._active_profile = json.load(f)
                self._last_mtime = current_mtime
                self.bus.publish(
                    "PROFILE_RELOADED",
                    {
                        "profile_name": self._active_profile.get("profile_name"),
                        "deadzone": self._active_profile.get("deadzone", 0.1),
                    },
                )
                return self._active_profile
        except (json.JSONDecodeError, OSError):
            pass
        return None

    def save_profile(self, filename: str, profile_data: dict[str, Any]) -> Path:
        file_path = self.profiles_dir / filename
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(profile_data, f, indent=2)
        self.load_all_profiles()
        return file_path

    def map_joystick_state(self, raw_state: dict[str, Any]) -> dict[str, Any]:
        axis_map = self._active_profile.get("axes", {})
        btn_map = self._active_profile.get("buttons", {})
        hat_map = self._active_profile.get("hats", {})

        mapped_axes = {
            axis_map.get(str(idx), f"unmapped_axis_{idx}"): val
            for idx, val in raw_state.get("axes", {}).items()
        }
        mapped_buttons = {
            btn_map.get(str(idx), f"unmapped_btn_{idx}"): val
            for idx, val in raw_state.get("buttons", {}).items()
        }
        mapped_hats = {
            hat_map.get(str(idx), f"unmapped_hat_{idx}"): val
            for idx, val in raw_state.get("hats", {}).items()
        }

        return {
            "profile": self._active_profile.get("profile_name", "None"),
            "axes": mapped_axes,
            "buttons": mapped_buttons,
            "hats": mapped_hats,
        }
