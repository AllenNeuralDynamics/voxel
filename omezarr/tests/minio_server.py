"""The handle of a throwaway MinIO server that the `minio` fixture in `conftest.py` starts. It is its own module, so
tests can name its type without importing a `conftest` module by name."""

from dataclasses import dataclass
from typing import Any

import boto3
from botocore.config import Config
from ome_zarr_writer import S3Store


@dataclass(frozen=True)
class Minio:
    """Handle to the running MinIO: endpoint/credentials plus helpers tests use to reach it."""

    endpoint: str
    user: str
    password: str
    bucket: str

    def client(self) -> Any:
        """A boto3 S3 client with the root creds (for bucket setup/inspection, not the writer)."""
        return boto3.client(
            "s3",
            endpoint_url=self.endpoint,
            aws_access_key_id=self.user,
            aws_secret_access_key=self.password,
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}),
        )

    def store(self) -> S3Store:
        """An `S3Store` pointing at this MinIO (creds resolve from the ambient env)."""
        return S3Store(endpoint=self.endpoint, region="us-east-1")
