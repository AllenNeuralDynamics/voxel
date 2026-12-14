"""s5cmd-backed file upload to S3.

`run_s5cmd` moves a group of files via a parallel ``s5cmd run``, run again after a wait when it
fails -- pure mechanism, no queue, threads, or state. Orchestration (queuing, backpressure, eviction) lives in the
caller (the writer), which is the pipeline owner.

The `S3Store` selects the connection: its endpoint and credential profile are passed as
``--endpoint-url`` / ``--profile`` flags and its region via a subprocess-scoped ``AWS_REGION``
(so concurrent uploads to different stores can't clash). Credentials themselves come from the
AWS chain (the profile, an instance role, or ambient env). The binary ships with the `s5cmd`
dependency.
"""

import logging
import os
import shlex
import shutil
import subprocess
import time
from dataclasses import dataclass
from functools import cache
from importlib.metadata import distribution
from pathlib import Path

from cloudpathlib import S3Path
from vxlib.s3 import AnonymousCredentials, ProfileCredentials, S3Store

log = logging.getLogger(__name__)


@cache
def s5cmd_binary() -> str:
    """Absolute path to the bundled s5cmd binary (the wheel ships it at
    ``s5cmd/bin/s5cmd`` -- skips the python console-script wrapper), with a PATH fallback."""
    for f in distribution("s5cmd").files or []:
        if str(f).replace("\\", "/").startswith("s5cmd/bin/s5cmd"):
            return str(Path(f.locate()).resolve())
    if found := shutil.which("s5cmd"):
        return found
    raise FileNotFoundError("s5cmd binary not found -- is the 's5cmd' package installed?")


@dataclass(frozen=True, slots=True)
class TransferJob:
    """One file to move: local ``src`` -> remote ``dest``."""

    src: Path
    dest: S3Path


class TransferError(RuntimeError):
    """An s5cmd upload failed (after its per-object retries and every run of the group)."""


def run_s5cmd(
    jobs: list[TransferJob],
    store: S3Store | None,
    *,
    numworkers: int,
    retry_count: int,
    batch_tries: int,
    batch_wait_s: float,
) -> int:
    """Upload one group via ``s5cmd run``, reaching S3 via `store` (an empty/``None`` store falls
    back to the ambient AWS environment); returns total bytes moved. s5cmd retries each object
    ``retry_count`` times, but not after every network error (such as macOS running out of socket
    buffers), so a failed run is run again for the whole group, up to ``batch_tries`` runs: after
    ``batch_wait_s``, doubled before each later run. Uploading a file again replaces it. Raises
    `TransferError` when the last run fails, with s5cmd's output in a note: with ``--json`` it has 1 line for each
    file that failed. Blocks until the group is durable in S3."""
    if not jobs:
        return 0
    total_bytes = sum(j.src.stat().st_size for j in jobs if j.src.exists())
    script = "\n".join(f"cp {shlex.quote(str(j.src))} {shlex.quote(str(j.dest))}" for j in jobs)
    creds = store.credentials if store else None
    connection = [
        *(["--endpoint-url", store.endpoint] if store and store.endpoint else []),
        *(["--profile", creds.name] if isinstance(creds, ProfileCredentials) else []),
        *(["--no-sign-request"] if isinstance(creds, AnonymousCredentials) else []),
    ]
    args = [
        s5cmd_binary(),
        "--json",
        *connection,
        "--numworkers",
        str(numworkers),
        "--retry-count",
        str(retry_count),
        "run",
    ]
    env = os.environ | ({"AWS_REGION": store.region} if store and store.region else {})
    attempt = 1
    while True:
        proc = subprocess.run(  # noqa: S603 - resolved executable, argument list, and no shell
            args,
            input=script,
            capture_output=True,
            text=True,
            check=False,
            env=env,
        )
        if proc.returncode == 0:
            return total_bytes
        failure = proc.stderr or proc.stdout
        if attempt == batch_tries:
            error = TransferError(f"Uploading {len(jobs)} files failed after {batch_tries} tries.")
            error.add_note(f"The output of s5cmd:\n{failure}")
            raise error
        wait = batch_wait_s * 2 ** (attempt - 1)
        log.warning(
            "Upload of %d files failed (try %d of %d), trying again in %g s:\n%s",
            len(jobs), attempt, batch_tries, wait, failure,
        )  # fmt: skip
        time.sleep(wait)
        attempt += 1
