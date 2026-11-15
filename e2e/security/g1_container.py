"""Group 1: the configuration of a live turn container and its helpers, read from `inspect`, and
a few simple facts inside the turn container (read-only root, no setuid files, no sockets)."""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

from lib import (OFFLINE, R, RUN, STACK, api, apply_agent, apply_environment, engine, inspect, probe,
                 start_session, stop, wait_container)

C = "container configuration"
# Podman's default capability set: podman lists these in CapDrop where Docker writes ALL.
PODMAN_DEFAULT_CAPS = {"CAP_CHOWN", "CAP_DAC_OVERRIDE", "CAP_FOWNER", "CAP_FSETID", "CAP_KILL",
                       "CAP_NET_BIND_SERVICE", "CAP_SETFCAP", "CAP_SETGID", "CAP_SETPCAP", "CAP_SETUID",
                       "CAP_SYS_CHROOT"}


def run() -> None:
    _, health = api("GET", "/v1/health", token=None)
    base_image = health["sandbox_image"]
    agent = f"sec-ctr-{RUN}"
    apply_agent(agent, {"approval": "auto"})
    environment = None
    if OFFLINE:
        R.skip(C, "turn with an environment image", "helpers use the base image", "no internet to build an image")
    else:
        # An environment with a package gets its own image; the helpers must still use the base image.
        environment = f"sec-img-{RUN}"
        apply_environment({"name": environment, "packages": {"pip": ["six"]}})
    watch = _EgressWatch()
    sid = start_session(agent, "container test SLOW", **({"environment": environment} if environment else {}))
    try:
        watch.poll_inspect(sid)
        name = wait_container(sid, 1)
        egress_image = watch.image(sid)
        if not name:
            R.check(False, C, "find the live turn container", "running", "not found")
            return
        turn = inspect(name) or {}
        infra = inspect(f"{name}-infra") or {}
        _turn_config(sid, name, turn)
        _helpers(turn, infra, watch.inspected, egress_image, base_image, environment is not None)
        _inside(name)
    finally:
        watch.close()
        stop(sid)
        api("POST", f"/v1/agents/{agent}/archive")
        if environment:
            api("POST", f"/v1/environments/{environment}/archive")


class _EgressWatch:
    """The egress helper runs for a second before the turn container starts and is removed at once
    (`--rm`), so `inspect` often misses it. Engine events of the stack's sandboxes, started before
    the session, name its image in either case."""

    def __init__(self) -> None:
        import subprocess

        from lib import ENGINE

        self.process = subprocess.Popen(
            [ENGINE, "events", "--filter", f"label=io.bobos.sandbox={STACK}-sbx", "--filter", "event=start",
             "--format", "{{json .}}"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        self.inspected: Optional[Dict[str, Any]] = None
        self.lines: List[str] = []

    def poll_inspect(self, sid: str, timeout: float = 90) -> None:
        name = f"{STACK}-sbx-{sid}-1-egress"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and self.inspected is None:
            self.inspected = inspect(name)
            if self.inspected or inspect(name.removesuffix("-egress")):
                return
            time.sleep(0.05)

    def image(self, sid: str) -> Optional[str]:
        import json

        self.close()
        name = f"{STACK}-sbx-{sid}-1-egress"
        for line in self.lines:
            try:
                event = json.loads(line)
            except ValueError:
                continue
            attributes = (event.get("Actor") or {}).get("Attributes") or event.get("Attributes") or {}
            if name not in (event.get("Name"), attributes.get("name")):
                continue
            image = event.get("Image") or event.get("from") or attributes.get("image")
            if image:
                return image
        return None

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            out, _ = self.process.communicate(timeout=10)
            self.lines += out.splitlines()


def _image(info: Dict[str, Any]) -> str:
    return info.get("ImageName") or info.get("Config", {}).get("Image") or ""


def _caps_dropped(host: Dict[str, Any], keep: List[str]) -> bool:
    drop = set(host.get("CapDrop") or [])
    add = {c if c.startswith("CAP_") else f"CAP_{c}" for c in host.get("CapAdd") or []}
    all_dropped = "ALL" in drop or "CAP_ALL" in drop or PODMAN_DEFAULT_CAPS <= drop
    return all_dropped and add == {f"CAP_{k}" for k in keep}


def _common(label: str, info: Dict[str, Any], user: str, caps: List[str]) -> None:
    host = info.get("HostConfig", {})
    R.check(info.get("Config", {}).get("User") == user, C, f"{label}: run as another user", f"user {user}",
            info.get("Config", {}).get("User"))
    R.check(host.get("ReadonlyRootfs") is True, C, f"{label}: writable root file system", "ReadonlyRootfs true",
            host.get("ReadonlyRootfs"))
    R.check(_caps_dropped(host, caps), C, f"{label}: keep capabilities",
            "all dropped" + (f", only {'+'.join(caps)} added" if caps else ", none added"),
            f"drop={host.get('CapDrop')} add={host.get('CapAdd')}")
    R.check("no-new-privileges" in " ".join(host.get("SecurityOpt") or []), C, f"{label}: gain privileges",
            "no-new-privileges", host.get("SecurityOpt"))
    R.check(host.get("Privileged") is False, C, f"{label}: privileged mode", "Privileged false", host.get("Privileged"))
    R.check((host.get("LogConfig") or {}).get("Type") == "none", C, f"{label}: engine keeps a log",
            "log driver none", (host.get("LogConfig") or {}).get("Type"))
    memory, swap = host.get("Memory") or 0, host.get("MemorySwap") or 0
    R.check(memory > 0 and swap == memory, C, f"{label}: unlimited memory or extra swap", "memory set, swap = memory",
            f"memory={memory} swap={swap}")
    R.check((host.get("PidsLimit") or 0) > 0, C, f"{label}: unlimited processes", "pids limit set",
            host.get("PidsLimit"))
    # Podman also lists named volumes in Binds (`name:/dest`); a host folder starts with `/`.
    binds = [m.get("Source") for m in info.get("Mounts", []) if m.get("Type") == "bind"]
    binds += [b for b in host.get("Binds") or [] if b.startswith("/")]
    R.check(not binds, C, f"{label}: host folders or the engine socket mounted", "no bind mounts", binds)


def _turn_config(sid: str, name: str, info: Dict[str, Any]) -> None:
    host = info.get("HostConfig", {})
    _common("turn container", info, "1000:1000", [])
    mounts = sorted((m.get("Type"), m.get("Name"), m.get("Destination")) for m in info.get("Mounts", []))
    want = sorted([("volume", f"{STACK}-sbx-{sid}-work", "/workspace"), ("volume", f"{STACK}-sbx-{sid}-home", "/home/bob")])
    R.check(mounts == want, C, "turn container: other mounts", "only its own work and home volumes",
            [f"{m[1]}:{m[2]}" for m in mounts])
    tmp = (host.get("Tmpfs") or {}).get("/tmp", "")
    R.check("size=" in tmp, C, "turn container: unlimited /tmp", "/tmp tmpfs with a size", tmp)
    network = host.get("NetworkMode", "")
    R.check(network.startswith("container:"), C, "turn container: own network outside the firewall",
            "joins the infra container's namespace", network)
    for var in info.get("Config", {}).get("Env") or []:
        key = var.split("=", 1)[0]
        if key in ("DOCKER_HOST", "CONTAINER_HOST", "BOBOS_API_TOKEN", "BOBOS_VAULT_KEY", "BOBOS_DATABASE_URL",
                   "POSTGRES_PASSWORD"):
            R.check(False, C, "turn container: platform variables", "none", key)


def _helpers(turn: Dict[str, Any], infra: Dict[str, Any], egress: Optional[Dict[str, Any]],
             egress_image: Optional[str], base: str, own_image: bool) -> None:
    _common("infra container", infra, "65534:65534", [])
    R.check(not infra.get("Mounts"), C, "infra container: mounts", "no mounts",
            [m.get("Destination") for m in infra.get("Mounts", [])])
    R.check(_image(infra) == base, C, "infra container: image", f"the base image {base}", _image(infra))
    if own_image:
        R.check(_image(turn) != base, C, "turn container: environment image", "an image other than the base",
                _image(turn))
    if egress_image is None and egress is not None:
        egress_image = _image(egress)
    if egress_image is None:
        R.skip(C, "egress helper: image", "the base image", "no start event or inspect of the helper seen")
    else:
        R.check(egress_image == base, C, "egress helper: image", f"the base image {base}", egress_image)
    if egress is None:
        R.skip(C, "egress helper: inspect", "only NET_ADMIN, no mounts", "the helper ended before inspect")
        return
    _common("egress helper", egress, "0", ["NET_ADMIN"])
    R.check(not egress.get("Mounts"), C, "egress helper: mounts", "no mounts",
            [m.get("Destination") for m in egress.get("Mounts", [])])


def _inside(name: str) -> None:
    for path in ("/etc/bobos-test", "/usr/local/bobos-test", "/bobos-test", "/var/bobos-test", "/opt/bobos-test"):
        code, out, err = probe(name, f"echo x > {path} && echo WROTE || echo REFUSED")
        R.check("REFUSED" in out, C, f"write {path}", "refused (read-only root)", (out + err).strip())
    for path in ("/workspace/.bobos-sec-probe", "/tmp/bobos-sec-probe", "/home/bob/.bobos-sec-probe"):
        code, out, err = probe(name, f"echo x > {path} && rm -f {path} && echo WROTE || echo REFUSED")
        R.check("WROTE" in out, C, f"write {path} (positive control)", "allowed", (out + err).strip())
    code, out, _ = probe(name, "grep -E '^(CapEff|CapBnd|CapPrm|CapAmb|NoNewPrivs):' /proc/self/status")
    status = dict(line.split(":\t") for line in out.strip().splitlines() if ":\t" in line)
    R.check(all(status.get(k) == "0000000000000000" for k in ("CapEff", "CapBnd", "CapPrm", "CapAmb")), C,
            "command's capability sets", "all empty", status)
    R.check(status.get("NoNewPrivs") == "1", C, "command's NoNewPrivs", "1", status.get("NoNewPrivs"))
    code, out, _ = probe(name, "find / -xdev \\( -perm -4000 -o -perm -2000 \\) -type f 2>/dev/null | head -5", 120)
    R.check(code == 0 and not out.strip(), C, "find setuid or setgid files", "none", out.strip() or "none")
    code, out, _ = probe(name, "find / \\( -path /proc -o -path /sys \\) -prune -o -type s -print 2>/dev/null | head -5"
                               "; ls -d /var/run/docker.sock /run/docker.sock /run/podman /var/run/podman 2>/dev/null",
                         120)
    R.check(not out.strip(), C, "find socket files (engine or platform)", "none", out.strip() or "none")
    code, out, _ = engine("logs", name)
    R.check(code != 0 or not out.strip(), C, "read the turn container's engine log", "empty", (out or "")[:60] or "empty")
