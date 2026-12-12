"""The pack's settings and their defaults, in one place.

The defaults below are the design's recommendations (design.md section 10) for decisions that
aren't settled yet; change them here and nowhere else:

- `on_cancel`: what ComfyUI's Cancel does to a ZeroGen run in flight (decision 6): `cancel` it,
  or `finish`, letting it finish in ZeroGen while ComfyUI stops waiting.
- `project` and `folder`: where results go when a node names no destination, for headless use
  (revision item 7). None means the API's default: the organization's default project, or a test
  credential's sandbox, and Unfiled.
- `inputs_folder`: the folder path, in the run's project, that local media a run node uploads as
  an input is filed into, so it stays out of Unfiled until the API can hide run inputs (design
  section 7). None leaves inputs in Unfiled. The API sandbox has no folders, so a test
  credential's inputs are never filed.

Settings are kept per ComfyUI user and API address, beside the credential, in
`user/__zerogen/<user>/<address>/settings.json`: ComfyUI's own settings store can't be read
without a browser request, and headless prompts need them too. They aren't secret.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from typing import Any, Literal

from .credentials import FILES, CredentialStore, write_private

Capability = Literal["image", "video"]
OnCancel = Literal["cancel", "finish"]

CAPABILITIES: tuple[Capability, ...] = ("image", "video")


@dataclass(frozen=True)
class Settings:
    on_cancel: OnCancel = "cancel"
    project: str | None = None
    folder: str | None = None
    inputs_folder: str | None = "ComfyUI inputs"

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


DEFAULTS = Settings()


class InvalidSettings(ValueError):
    def __init__(self, param: str, message: str) -> None:
        super().__init__(message)
        self.param = param
        self.message = message


def apply(current: Settings, changes: dict[str, Any]) -> Settings:
    """`current` with `changes` applied, after checking each. Unknown names are refused."""
    updated = current
    for name, value in changes.items():
        if name == "on_cancel":
            if value not in ("cancel", "finish"):
                raise InvalidSettings(name, "on_cancel is cancel or finish.")
            updated = replace(updated, on_cancel=value)
        elif name in ("project", "folder"):
            if value is not None and (not isinstance(value, str) or not value.strip()):
                raise InvalidSettings(name, f"{name} is an ID, or null for the default.")
            updated = replace(updated, **{name: value.strip() if value else None})
        elif name == "inputs_folder":
            updated = replace(updated, inputs_folder=_folder_path(name, value))
        else:
            raise InvalidSettings(name, f"No setting named {name}.")
    if updated.folder is not None and updated.project is None:
        raise InvalidSettings("folder", "A default folder needs a default project.")
    return updated


MAX_FOLDER_PATH = 200


def _folder_path(param: str, value: Any) -> str | None:
    """A folder path such as `ComfyUI inputs` or `SH010/inputs`; None or blank for none."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str):
        raise InvalidSettings(param, f"{param} is a folder path, or null for none.")
    names = [name.strip() for name in value.split("/")]
    if not all(names) or len(value) > MAX_FOLDER_PATH:
        raise InvalidSettings(
            param, f"{param} is folder names joined by /, at most {MAX_FOLDER_PATH} characters."
        )
    return "/".join(names)


class SettingsStore:
    def __init__(self, credentials: CredentialStore) -> None:
        self.credentials = credentials

    def load(self, user: str) -> Settings:
        """The user's settings; the defaults for anything not stored or no longer valid."""
        path = self.credentials.folder(user) / "settings.json"
        try:
            with FILES:
                text = path.read_text(encoding="utf-8")
            stored = json.loads(text)
        except (FileNotFoundError, ValueError):
            return DEFAULTS
        if not isinstance(stored, dict):
            return DEFAULTS
        settings = DEFAULTS
        # In the fields' order, not the file's: a folder is checked against its project. A name
        # no longer a setting, such as an older version's cap_usd, is left out.
        for name in [n for n in DEFAULTS.to_json() if n in stored]:
            value = stored[name]
            try:
                settings = apply(settings, {name: value})
            except InvalidSettings:
                continue  # a hand-edited or older value: keep the default
        return settings

    def update(self, user: str, changes: dict[str, Any]) -> Settings:
        with FILES:  # two saves at once each keep their change
            settings = apply(self.load(user), changes)
            path = self.credentials.folder(user) / "settings.json"
            write_private(path, json.dumps(settings.to_json()))
        return settings
