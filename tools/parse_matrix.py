#!/usr/bin/env python3
import json, os, re, subprocess, sys, urllib.request

readme = sys.argv[1] if len(sys.argv) > 1 else "README.md"

# --- 1. parse the markdown compatibility table -------------------------------
rows, in_table = [], False
for raw in open(readme):
    line = raw.strip()
    if line.startswith("| Cilium Version"):
        in_table = True
        continue
    if in_table:
        if not line.startswith("|"):
            break
        if set(line) <= set("|-: "):      # separator row
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) >= 2:
            rows.append((cols[0], cols[1]))   # (cilium, envoy)

# --- 2a. keep only the newest patch within each Cilium minor -----------------
# Toggle with LATEST_PATCH_ONLY (default "true"); "false" builds every patch.
def ver(v):
    m = re.match(r"v(\d+)\.(\d+)\.(\d+)$", v)
    return tuple(int(x) for x in m.groups()) if m else None

if os.environ.get("LATEST_PATCH_ONLY", "true") == "true":
    newest = {}                       # minor -> (version_tuple, cilium, envoy)
    for cil, env in rows:
        t = ver(cil)
        if not t:                     # skip "(main)" and similar
            continue
        minor = (t[0], t[1])
        if minor not in newest or t > newest[minor][0]:
            newest[minor] = (t, cil, env)
    selected = [(c, e) for _, c, e in newest.values()]
else:
    selected = rows

# --- 2b. resolve each Cilium release's EXACT pinned cilium-envoy commit -------
# Cilium checks the proxy git SHA, not just the Envoy version, so we must build
# the precise commit each release pins. Its Helm chart records a cilium-envoy
# image tag shaped like  v1.35.9-1748963950-8ce3bb4eca0...  (envoy-ts-proxysha).
def pinned_commit(cilium):
    url = (f"https://raw.githubusercontent.com/cilium/cilium/{cilium}"
           f"/install/kubernetes/cilium/values.yaml")
    try:
        data = urllib.request.urlopen(url, timeout=30).read().decode()
    except Exception as e:
        print(f"WARN: cannot fetch values.yaml for {cilium}: {e}", file=sys.stderr)
        return None
    m = re.search(r"(v\d+\.\d+\.\d+)-\d+-([0-9a-f]{40})", data)
    return (m.group(1), m.group(2)) if m else None

# --- 2c. dedupe by pinned proxy commit ---------------------------------------
groups = {}                          # proxy_sha -> {envoy, sha, ciliums:[]}
for cil, env in selected:
    if "(" in cil or "x" in env:      # skip moving targets: (main) / v1.36.x
        continue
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
