# Agno patches

Bob OS pins `agno==3.2.0` and changes it only through these patch files. Apply
them to every environment that imports Agno: the sandbox image, the server
image and every development virtualenv.

```bash
sh runtime/agno-patches/apply.sh <site-packages>
# for example: sh runtime/agno-patches/apply.sh runtime/.venv/lib/python3.12/site-packages
```

`apply.sh` checks that the installed Agno is 3.2.0, skips a patch that is
already applied, and stops with exit code 1, without changing that patch's
files, when a patch neither applies nor is applied. It is safe to run twice.
Run it again after `uv sync` or `pip install` reinstalls Agno.

## 01-bob-sandbox-runtime.patch: Bob as a sandbox runtime

Agno 3.2.0 hardcodes its sandbox runtimes (Claude, Codex and a test fixture) in
three places. This patch adds `bob` and a small registry for adapters that live
outside Agno, so the runtime imports the adapter without naming it in code.

| File | Hunk | Why |
|---|---|---|
| `sandbox/protocol.py` | `NATIVE_SESSION_KEYS["bob"] = "bob_session_id"` | The coordinator and the runtime find a runtime's own conversation id in session data through this map. Without the entry, `NATIVE_SESSION_KEYS[sdk]` raises `KeyError`, and the fail-closed restore check cannot work. |
| `sandbox/protocol.py` | New `EXTERNAL_RUNTIMES = {"bob": ("bobos_agent", "BobAgent")}` | The one place that names the adapter's module and class. The sandbox image installs `bobos_agent`. |
| `sandbox/protocol.py` | `validate_request` accepts the names in `EXTERNAL_RUNTIMES` | Host and runtime both reject any other name with "Unsupported runtime SDK". |
| `sandbox/coordinator.py` | Import `EXTERNAL_RUNTIMES`; `astream` accepts its names | A second hardcoded list of runtime names. |
| `sandbox/runtime.py` | `_agent` builds an external adapter with `import_module` and drops `keep_uploads` | `_agent` builds only `ClaudeAgent` or `CodexAgent` and turns any other name into `CodexAgent`. `keep_uploads` is a Claude/Codex setting that the Bob adapter does not have. |
| `sandbox/runtime.py` | `_execute_harness` passes the run's `metadata` to `agent.arun`, for external runtimes only | The coordinator sends the caller's run metadata to the container, but the runtime does not hand it to the adapter. Bob OS passes the per-session input (`metadata["bobos"]["repository"]`) this way. Claude and Codex are unchanged. |
| `sandbox/_harness.py` | `_HARNESS_ENV_KEYS["bob"] = ("BOB_API_KEY",)` | Forwards the key from the host environment when the sandbox's own `env` does not set it. Optional: the Bob OS server passes the key in the sandbox `env`. |

## 02-podman-compat.patch: DockerSandbox on Podman

Carried over unchanged from the proof. Each hunk fixes one failure found by
running on Podman 5.6.2 (client) / 5.2.1 (server), rootful machine with SELinux.
Written to stay valid on Docker; not run on a Docker daemon.

| File | Hunk | Failure on Podman |
|---|---|---|
| `sandbox/docker/sandbox.py`, `aget` | Compare "no such container" in lower case | Podman writes the message in lower case, so a missing container was an error instead of `None`. |
| `sandbox/docker/sandbox.py`, `acreate` | `--volume name:/path:nocopy,Z` in place of `--mount ...,volume-nocopy` | Podman rejects the mount option `volume-nocopy`. `Z` gives the volume root the container's SELinux label; without it, files restored by `cp` get a label the container cannot read. |
| `sandbox/docker/sandbox.py`, `acreate` | No `uid=`/`gid=` on `--tmpfs /tmp` | Podman rejects them; mode 1777 already lets uid 1000 write. |
| `sandbox/docker/sandbox.py`, `_ensure_volume` | Compare only the volume options Agno set | Podman adds `UID`, `GID` and `SIZE`, so every second turn failed with "volume ... mismatch". |
| `sandbox/docker/transfer.py`, `_combine` | Put the root name in front of entries that `podman cp` exports without it | `podman cp container:/workspace -` names a volume mount point's root `""` and its entries `/a.txt`, which Agno refuses as "Unsafe checkpoint path". |

## 03-bob-stored-agent.patch: store a BobAgent as a component

| File | Hunk | Why |
|---|---|---|
| `agents/_storage.py` | `STORABLE_ADAPTERS["bob-agent-sdk"] = ("bobos_agent", "BobAgent")` | `BobAgent.to_dict()` writes `sdk: "bob-agent-sdk"`. Loading a stored config (`BaseExternalAgent.from_dict`, `load`, AgentOS's registry) picks the adapter class from this map, which names only Claude and Codex. Without the entry a stored Bob agent cannot be rebuilt. |

## Not changed

- `network="isolated"` still does not work on Podman (Agno's bridge option is
  Docker-only). `bobos_agent.sandbox.build_sandbox` creates a named network
  instead, so no patch is needed.
- `DEFAULT_NATIVE_EXCLUSIONS` in `sandbox/transfer.py` lists only Claude and
  Codex credential files. With API-key login Bob stores no credential under
  `~/.bob`, so nothing is excluded for Bob. If Bob ever stores OAuth tokens there
  (`mcp-oauth-tokens-v2.json`), they would go into checkpoints.
