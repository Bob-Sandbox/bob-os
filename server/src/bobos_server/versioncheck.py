"""The version guard: the server and its sandbox image must come from the same release.

Each Bob OS image carries `org.opencontainers.image.version`. An environment image that the
server builds on top of the sandbox image inherits the label. A sandbox image with another
version is refused, unless BOBOS_ALLOW_VERSION_MISMATCH=1. An image without the label (an
operator's own image in an environment's `image`) is allowed, with a warning in the log.
"""

from __future__ import annotations

import logging

from bobos_server import engine as eng
from bobos_server.errors import ApiError

log = logging.getLogger("bobos.versions")

PULL_SECONDS = 900


def mismatch(labels: dict[str, str] | None, version: str) -> str | None:
    """The image's version when it is labelled with another one than `version`."""
    found = image_version(labels)
    return found if found and found != version else None


def image_version(labels: dict[str, str] | None) -> str | None:
    """The OCI version label, else `io.bobos.version` (the only one on images before 0.2)."""
    labels = labels or {}
    return labels.get(eng.VERSION_LABEL) or labels.get("io.bobos.version")


def message(image: str, found: str, version: str) -> str:
    return (f"The sandbox image {image} has version {found}, but this server is {version}. Use the sandbox "
            f"image of the same release (BOBOS_SANDBOX_IMAGE), or set BOBOS_ALLOW_VERSION_MISMATCH=1.")


class ImageGuard:
    def __init__(self, binary: str, version: str, allow: bool) -> None:
        self.binary, self.version, self.allow = binary, version, allow
        self._unlabelled: set[str] = set()

    async def labels(self, image: str, pull: bool) -> dict[str, str] | None:
        labels = await eng.image_labels(self.binary, image)
        if labels is None and pull:
            log.info("pulling sandbox image %s", image)
            code, output = await eng.run(self.binary, "pull", image, timeout=PULL_SECONDS)
            if code != 0:
                raise ApiError(503, "sandbox_image_missing",
                               f"The sandbox image {image} is not present and cannot be pulled: {output.strip()[-500:]}")
            labels = await eng.image_labels(self.binary, image)
        return labels

    async def startup(self, image: str) -> None:
        """At server start: refuse a present default image of another version (a RuntimeError)."""
        labels = await eng.image_labels(self.binary, image)
        if labels is None:
            log.info("sandbox image %s is not present yet; its version is checked before the first turn", image)
            return
        self._judge(image, labels, RuntimeError)

    async def check(self, image: str) -> None:
        """Before a turn: pulls a missing image, then refuses another version (a 409)."""
        labels = await self.labels(image, pull=True)
        self._judge(image, labels, None)

    def _judge(self, image: str, labels: dict[str, str] | None, error: type | None) -> None:
        found = mismatch(labels, self.version)
        if found is None:
            if not image_version(labels) and image not in self._unlabelled:
                self._unlabelled.add(image)
                log.warning("sandbox image %s has no %s label; its version is not checked", image, eng.VERSION_LABEL)
            return
        if self.allow:
            log.warning("sandbox image %s is %s, server is %s (allowed by BOBOS_ALLOW_VERSION_MISMATCH)",
                        image, found, self.version)
            return
        text = message(image, found, self.version)
        raise (error(text) if error else ApiError(409, "sandbox_version_mismatch", text))
