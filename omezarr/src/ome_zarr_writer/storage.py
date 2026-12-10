"""Local and S3 destinations for a dataset. Staged writes use local scratch until the shards have uploaded."""

from functools import lru_cache
from pathlib import Path
from typing import Self

from cloudpathlib import S3Client, S3Path
from pydantic import Field, model_validator
from vxlib.s3 import AnonymousCredentials, ProfileCredentials, S3Store
from vxlib.schema import FrozenModel


@lru_cache
def _s3_client(store: S3Store) -> S3Client:
    """Reuse a cloudpathlib client per connection so constructing another target can reuse the boto session."""
    creds = store.credentials
    profile_name = creds.name if isinstance(creds, ProfileCredentials) else None
    return S3Client(
        endpoint_url=store.endpoint,
        profile_name=profile_name,
        no_sign_request=isinstance(creds, AnonymousCredentials),
    )


class StagingConfig(FrozenModel):
    """Tuning for staged (scratch → S3) upload."""

    max_pending: int = 4  # batches uploaded-or-queued before the flush blocks (bounds scratch growth)
    numworkers: int = 256  # s5cmd parallelism per invocation
    retry_count: int = 10  # s5cmd per-object retries; s5cmd does not retry some network errors
    batch_tries: int = Field(default=3, ge=1)  # s5cmd runs per batch: a failed run is run again after a wait
    batch_wait_s: float = Field(default=5.0, ge=0)  # the wait before the 2nd try, doubled before each later one


class Local(FrozenModel):
    """Write directly to a local directory."""

    target: Path


class _S3(FrozenModel):
    """Common S3 fields: the ``target`` (bound at construction to a cloudpathlib client for the
    connection, so cloudpathlib operations reach the endpoint) and the ``store`` connection (also
    used to configure the TensorStore and s5cmd clients, which don't take a cloudpathlib client)."""

    target: S3Path
    store: S3Store

    @model_validator(mode="after")
    def _bind_client(self) -> Self:
        # `store` is hashable at runtime (frozen model) so it's a valid lru_cache key; pydantic's stub
        # still types __hash__ as None, so pyright can't see that — hence the ignore.
        client = _s3_client(self.store)  # pyright: ignore[reportArgumentType]
        # Frozen model: assign via object.__setattr__ (plain `self.target =` raises "Instance is frozen").
        object.__setattr__(self, "target", S3Path(str(self.target), client=client))
        return self


class DirectS3(_S3):
    """Write straight to S3 — the array writers author shards at the S3 target directly."""


class StagedS3(_S3):
    """Write shards to a local scratch dir, then upload them to the S3 target."""

    scratch: Path
    tuning: StagingConfig = StagingConfig()


Storage = Local | DirectS3 | StagedS3
"""The writer appends the dataset suffix to the target if needed."""
