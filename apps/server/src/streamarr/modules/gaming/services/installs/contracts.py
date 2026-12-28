"""Commands shared by the UI, worker and optional setup assistant.

No model exposes a host bind, an image name, an interpreter or environment
credentials. Runner and image are always resolved on the server.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Annotated, Literal
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    model_validator,
)

from streamarr.integrations.launchers import proton, wine
from streamarr.integrations.launchers.inventory import valid_ref
from streamarr.integrations.launchers.managed import validate_command
from streamarr.modules.gaming.services.runner_catalog import validate_save_folders

from . import storage

Name = Annotated[
    str, Field(min_length=1, max_length=512), AfterValidator(storage.relative)
]
# Do not let untrusted package or model text reorder the displayed approval.
READABLE = r"^[^\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]+$"
Text = Annotated[str, Field(min_length=1, max_length=100, pattern=READABLE)]
Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Runtime = Literal["wine", "linux", "proton"]
Store = Literal["steam", "gog", "epic", "amazon"]
Host = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False)


class Registration(Strict):
    game: UUID
    directory: Name
    source: Literal["local"] | Store = "local"
    product: str = Field("", max_length=128, pattern=r"^[A-Za-z0-9_.:-]*$")
    edition: Text = "Standard"
    release: Text

    @model_validator(mode="after")
    def store_id(self):
        if self.source != "local" and not valid_ref(self.source, self.product):
            raise ValueError("A store package requires an exact product ID")
        return self


class Version(Strict):
    attempt: UUID
    version: int = Field(ge=1)


class Program(Strict):
    executable: Name
    working: Name | Literal[""] = ""
    arguments: list[Annotated[str, Field(max_length=256)]] = Field(
        default_factory=list, max_length=24
    )

    @model_validator(mode="after")
    def program(self):
        validate_command(self.executable, self.arguments, self.working)
        return self


class Step(Program):
    purpose: str = Field(min_length=1, max_length=256, pattern=READABLE)
    changes: str = Field(min_length=1, max_length=512, pattern=READABLE)


class Plan(Strict):
    method: Literal["portable", "installer"]
    runner: Runtime
    proton_version: str | None = None
    wine_version: str | None = None
    host: Host = "default"
    edition: Text = "Standard"
    components: list[Name] = Field(default_factory=list, max_length=100)
    required: list[Name] = Field(default_factory=list, max_length=512)
    main: Program | None = None
    before: list[Step] = Field(default_factory=list, max_length=6)
    working_bytes: int = Field(default=8 * 1024**3, ge=1, le=storage.MAX_BYTES)
    trusted_stamp: Hash | None = None
    trusted: Literal[True]
    verified_list: Literal[True]
    agent: StrictBool = False

    @model_validator(mode="after")
    def method_fields(self):
        if self.runner == "proton":
            if self.proton_version not in proton.BUILDS:
                raise ValueError("Select an available GE-Proton version")
        elif self.proton_version is not None:
            raise ValueError("Only GE-Proton uses a Proton version")
        if self.wine_version is not None and (
            self.runner != "wine" or self.wine_version not in wine.VERSIONS
        ):
            raise ValueError("Select an available version for the Wine runner")
        if self.method == "installer" and self.main is None:
            raise ValueError("Select the setup program")
        if self.method == "portable" and (self.main or self.before or self.agent):
            raise ValueError("A portable build runs no installer")
        return self


class RuntimeOptions(Strict):
    # These are the per-title switches from PC runtime settings. No loader,
    # registry, command, credential or filesystem overrides.
    DXVK_FRAME_RATE: int | None = Field(default=None, ge=0, le=500)
    DXVK_ENABLE_NVAPI: Literal["0", "1"] | None = None
    WINEESYNC: Literal["0", "1"] | None = None
    WINEFSYNC: Literal["0", "1"] | None = None


class Draft(Program):
    options: RuntimeOptions = Field(default_factory=RuntimeOptions)
    workspace: StrictBool = True
    saves: list[Name] = Field(default_factory=list, max_length=8)
    mods: list[Name] = Field(default_factory=list, max_length=8)
    writable: list[Name] = Field(default_factory=list, max_length=8)
    initialize: list[Step] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def private_folders(self):
        branches = self.saves + self.mods + self.writable
        if branches and not self.workspace:
            raise ValueError(
                "Enable the private workspace to configure private folders"
            )
        validate_save_folders(self.saves)
        programs = [
            PurePosixPath(step.executable.casefold())
            for step in (self, *self.initialize)
        ]
        seen: list[PurePosixPath] = []
        for name in branches:
            path = PurePosixPath(name.casefold())
            if (
                any(p.is_relative_to(path) or path.is_relative_to(p) for p in seen)
                or any(program.is_relative_to(path) for program in programs)
                or PurePosixPath(self.working.casefold()).is_relative_to(path)
            ):
                raise ValueError("Private folders must be separate from the executable")
            seen.append(path)
        return self


class Sharing(Strict):
    # Zero means no additional seat limit. The regular server and account
    # limits are evaluated independently. Store builds require a finite limit.
    seats: int = Field(default=0, ge=0, le=64)
    players: list[UUID] = Field(default_factory=list, max_length=256)
    requires_separate_installation: StrictBool = False


class Operation(Version):
    action: Literal[
        "unpack",
        "stage",
        "start",
        "takeover",
        "approve_step",
        "approve_input",
        "reject_step",
        "finish",
        "test",
        "confirm_test",
        "reject_test",
        "publish",
        "rollback",
        "cancel",
        "retry",
        "uninstall",
        "sharing",
        "refresh",
        "discard",
        "retry_cleanup",
    ]
    archive: Name | None = None
    plan: Plan | None = None
    draft: Draft | None = None
    sharing: Sharing | None = None
    approval: Hash | None = None
    confirmed: StrictBool = False
