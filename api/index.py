"""Vercel entrypoint: read-only dashboards served from the latest published snapshot. No trading, no secrets beyond dashboard tokens."""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from anchorline.clock import FixedClock  # noqa: E402
from anchorline.dashboard import AuthConfig  # noqa: E402
from anchorline.snapshot import SnapshotHost  # noqa: E402
from anchorline.store import Store  # noqa: E402
from anchorline.web import create_app  # noqa: E402

PATHNAME = "snapshots/latest.db.gz"


class BlobStorage:
    """Private Vercel Blob (docs: vercel.com/docs/vercel-blob/python-sdk-reference). Credentials come from the project's Blob env vars."""

    def __init__(self) -> None:
        from vercel.blob import sync as blob  # imported lazily so tests and local runs do not need the package
        self.blob = blob

    def get(self):
        try:
            return self.blob.get_blob(PATHNAME, access="private").body
        except Exception as e:
            if type(e).__name__ == "BlobNotFoundError":
                return None
            raise

    def put(self, data: bytes) -> None:
        self.blob.put_blob(PATHNAME, data, access="private", content_type="application/gzip", allow_overwrite=True, add_random_suffix=False)


def _build(path: str, entries_enabled: bool, published):
    return create_app(Store(path), clock=FixedClock(published), entries_enabled=entries_enabled,
                      auth=AuthConfig.from_env(dict(os.environ)))


app = SnapshotHost(BlobStorage(), dict(os.environ), _build)
