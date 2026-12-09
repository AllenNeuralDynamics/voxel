"""The station's own configuration and identity: ``station.yaml`` in the station folder."""

from pathlib import Path
from typing import Literal, Self
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
from pydantic_settings import BaseSettings, EnvSettingsSource, PydanticBaseSettingsSource
from vxlib.issues import Level, Problems

from vxl import system
from vxl._utils.files import save_yaml
from vxl.metadata import BASE_METADATA_SCHEMA, resolve_metadata_class
from vxl.station.codes import StationIssueCode
from vxl.station.errors import StationNotConfiguredError
from vxl.storage import PathTemplate
from vxl.system import System


class StationInfo(BaseModel):
    """Stable public identity of a Voxel control station."""

    model_config = ConfigDict(frozen=True)

    id: UUID
    name: str


class ServerSettings(BaseModel):
    """The `server` section controls how `vxl station start` serves the station app."""

    model_config = ConfigDict(frozen=True)

    port: int = Field(default=8000, ge=1, le=65535, description="Port to open in the browser.")
    command: str | None = Field(default=None, description="Executable to launch in place of the built-in Voxel server.")
    web: Path | None = Field(
        default=None, description="Folder containing a built web app to serve in place of the bundled app."
    )


class _SystemFieldsEnvSource(EnvSettingsSource):
    """Restrict station env overrides to machine policy; identity remains file-backed."""

    def __call__(self) -> dict[str, object]:
        return {key: value for key, value in super().__call__().items() if key in System.model_fields}


class StationConfig(System):
    """The station's settings. Voxel reads `station.yaml` from the Voxel home folder (normally `~/.voxel`), and
    `vxl station init` writes it. Environment variables can override machine storage and memory settings."""

    schema_version: Literal[1] = 1
    id: UUID = Field(
        description="Station identifier assigned by `vxl station init`. Keep it when renaming the station."
    )
    name: str = Field(min_length=1, description="Station name shown to operators.")
    metadata_schemas: dict[str, str] = Field(
        default_factory=dict,
        description="Maps each task form label to the dotted Python path of an `ExperimentMetadata` subclass.",
    )
    run_folder: str = Field(
        default=PathTemplate.RUN_FOLDER,
        description=(
            "Name of the run folder under the storage root. "
            f"Use one path component and include `{{{PathTemplate.START_TIME}}}`."
        ),
    )
    server: ServerSettings = Field(default_factory=ServerSettings)

    @field_validator("run_folder")
    @classmethod
    def _check_run_folder(cls, value: str) -> str:
        template = PathTemplate(value)
        if template.depth != 1:
            raise ValueError(f"{value!r} names more than 1 folder")
        if unknown := sorted(template.names - PathTemplate.RUN_VALUES):
            raise ValueError(f"{', '.join(unknown)} are not values of a run: use {sorted(PathTemplate.RUN_VALUES)}")
        if PathTemplate.START_TIME not in template.names:
            raise ValueError(f"{value!r} needs {{{PathTemplate.START_TIME}}}, so that each run has its own folder")
        return value

    def metadata_menu(self) -> dict[str, str]:
        """The metadata forms that this station offers: the base form, then each of ``metadata_schemas`` that
        names a metadata class."""
        found = {name: target for name, target in self.metadata_schemas.items() if self._metadata_error(target) is None}
        return {"Base": BASE_METADATA_SCHEMA, **found}

    def problems(self) -> Problems:
        """What is wrong with the config that the station works around: each entry of ``metadata_schemas`` that
        names no metadata class, left out of the menu."""
        problems = Problems()
        for name, target in self.metadata_schemas.items():
            if (error := self._metadata_error(target)) is not None:
                message = f"The metadata form '{name}' is left out: {error}"
                problems.add(
                    StationIssueCode.STATION_METADATA_SCHEMA, message, "metadata_schemas", name, level=Level.WARNING
                )
        return problems

    @staticmethod
    def _metadata_error(target: str) -> str | None:
        try:
            resolve_metadata_class(target)
        except (ImportError, AttributeError, TypeError, ValueError) as error:
            return str(error)
        return None

    @classmethod
    def station_dir(cls) -> Path:
        """Voxel home holds the station configuration, installed instruments, and records database."""
        return system.voxel_home()

    @classmethod
    def config_path(cls) -> Path:
        return cls.station_dir() / "station.yaml"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Constructor arguments take precedence, followed by machine environment settings, then station.yaml."""
        del env_settings, dotenv_settings, file_secret_settings
        return (
            init_settings,
            _SystemFieldsEnvSource(settings_cls),
            system.yaml_source(settings_cls, cls.config_path()),
        )

    @classmethod
    def load(cls) -> Self:
        """Load the control station or explain how to initialize one."""
        path = cls.config_path()
        if not path.is_file():
            raise StationNotConfiguredError(
                f"No control station configured at {path}. Initialize one with `vxl station init <name>`."
            )
        return cls()  # pyright: ignore[reportCallIssue] -- required fields come from the checked YAML source

    @classmethod
    def initialize(cls, name: str, *, station_id: UUID | None = None) -> Self:
        """Create ``station.yaml`` from the effective System config, refusing to overwrite it."""
        path = cls.config_path()
        if path.exists():
            raise FileExistsError(f"A control station is already configured at {path}")

        machine = System()
        station_config = cls(
            schema_version=1,
            id=station_id or uuid4(),
            name=name,
            store=machine.store,
            scratch=machine.scratch,
            max_ram_fraction=machine.max_ram_fraction,
            remotes=machine.remotes,
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        save_yaml(path, station_config)
        return station_config

    @property
    def info(self) -> StationInfo:
        """Return the bounded station identity safe to expose to clients."""
        return StationInfo(id=self.id, name=self.name)


__all__ = ["ServerSettings", "StationConfig", "StationInfo"]
