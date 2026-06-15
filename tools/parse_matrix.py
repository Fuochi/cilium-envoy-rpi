#!/usr/bin/env python3
"""Build the list of cilium-envoy images to publish.

Enumerates real Cilium stable releases straight from cilium/cilium (the
cilium/proxy README matrix lags and often lists only the .0 patch of a minor),
keeps the newest patch of each of the most recent KEEP_MINORS minors -- or every
patch when LATEST_PATCH_ONLY="false" -- reads each release's EXACT pinned
cilium-envoy commit from its Helm chart, and dedupes by that commit.
"""
import json, os, re, subprocess, sys

KEEP_MINORS       = int(os.environ.get("KEEP_MINORS", "3"))
LATEST_PATCH_ONLY = os.environ.get("LATEST_PATCH_ONLY", "true") == "true"

def ver(v):
    m = re.match(r"v(\d+)\.(\d+)\.(\d+)$", v)   # stable vX.Y.Z only (skip -rc/-pre)
    return tuple(int(x) for x in m.groups()) if m else None

def gh(*args):
    return subprocess.check_output(["gh", "api", *args],
                                   stderr=subprocess.DEVNULL).decode()

# --- 1. enumerate real Cilium stable release tags ----------------------------
tags = gh("--paginate", "/repos/cilium/cilium/tags", "--jq", ".[].name").split()
stable = sorted({t for t in tags if ver(t)}, key=ver)

# --- 2a. choose which Cilium versions to publish -----------------------------
newest = {}                                  # (maj,min) -> (tuple, tag)
for t in stable:
    vt = ver(t); minor = (vt[0], vt[1])
    if minor not in newest or vt > newest[minor][0]:
        newest[minor] = (vt, t)

keep = set(sorted(newest, reverse=True)[:KEEP_MINORS])   # newest KEEP_MINORS minors
if LATEST_PATCH_ONLY:
    selected = [newest[m][1] for m in keep]                       # newest patch / minor
else:
    selected = [t for t in stable if (ver(t)[0], ver(t)[1]) in keep]   # every patch

# --- 2b. resolve each release's EXACT pinned cilium-envoy commit -------------
# Cilium checks the proxy git SHA, not just the Envoy version. Each release's
# Helm chart pins a cilium-envoy image tag shaped  v1.35.9-1748963950-8ce3bb4...
def pinned_commit(cilium):
    api = ("/repos/cilium/cilium/contents/"
           f"install/kubernetes/cilium/values.yaml?ref={cilium}")
    try:
        data = gh(api, "-H", "Accept: application/vnd.github.raw")
    except Exception as e:
        print(f"WARN: cannot read values.yaml for {cilium}: {e}", file=sys.stderr)
        return None
    m = re.search(r"(v\d+\.\d+\.\d+)-\d+-([0-9a-f]{40})", data)
    return (m.group(1), m.group(2)) if m else None
# unused-legacy: https://raw.githubusercontent.com/cilium/cilium/{cilium}"

# --- 2c. dedupe by pinned proxy commit ---------------------------------------
groups = {}                          # proxy_sha -> {envoy, sha, ciliums:[]}
for cil in selected:
    pin = pinned_commit(cil)
    if not pin:
        continue
    envoy, sha = pin
    g = groups.setdefault(sha, {"envoy": envoy, "sha": sha, "ciliums": []})
    g["ciliums"].append(cil)

# --- 3. find tags already in GHCR so we only build what's new ----------------
owner = os.environ["OWNER"]
existing = set()
try:
    out = subprocess.check_output(
        ["gh", "api", "--paginate",
         f"/users/{owner}/packages/container/cilium-envoy/versions",
         "--jq", ".[].metadata.container.tags[]"],
        stderr=subprocess.DEVNULL).decode()
    existing = set(out.split())
except Exception:
    pass   # package may not exist yet on the first run

force = os.environ.get("FORCE_ALL", "false") == "true"
include = []
for sha, g in sorted(groups.items(), key=lambda kv: kv[1]["envoy"]):
    tag = f"{g['envoy']}-{sha[:12]}-arm64-rpi"   # canonical, unique per commit
    if not force and tag in existing:
        continue
    include.append({"envoy": g["envoy"], "sha": sha, "tag": tag,
                    "ciliums": " ".join(g["ciliums"])})

matrix = {"include": include}
with open(os.environ["GITHUB_OUTPUT"], "a") as f:
    f.write(f"matrix={json.dumps(matrix)}\n")
    f.write(f"any={'true' if include else 'false'}\n")
print(json.dumps(matrix, indent=2))
