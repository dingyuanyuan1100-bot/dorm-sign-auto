#!/usr/bin/env python3
"""Mirror GitHub releases (metadata + assets) from a private repo to a public one.

Usage:
  python gh_mirror_releases.py plan          # dry-run: show what would be created
  python gh_mirror_releases.py apply         # create missing releases + upload assets
  python gh_mirror_releases.py apply --only v2.0.25

Token: env GH_TOKEN (needs write on both repos).
Design notes:
  - Tags are already pushed to the destination, so releases bind existing tags
    (no auto-generated lightweight tag pointing at default branch).
  - Asset download: the API returns 302 to a signed S3 URL. Authorization must
    NOT be forwarded to that URL, so redirects are followed manually.
  - Idempotent: existing release with same-named asset is skipped, so a failed
    run can simply be re-executed.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

SRC = os.environ.get("SRC_REPO", "Cogmint/dorm-sign")
DST = os.environ.get("DST_REPO", "dingyuanyuan1100-bot/dorm-sign-auto")
API = "https://api.github.com"
TMP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_mirror_tmp")

TOKEN = os.environ.get("GH_TOKEN", "").strip()
if not TOKEN:
    sys.exit("GH_TOKEN missing")


def _opener(redirect=True):
    handlers = [urllib.request.ProxyHandler({})]
    if not redirect:
        handlers.append(_NoRedirect())
    return urllib.request.build_opener(*handlers)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def req(method, url, data=None, ctype="application/json", raw=False, timeout=180):
    body = None
    if data is not None:
        body = data if raw else json.dumps(data).encode()
    r = urllib.request.Request(url, data=body, method=method)
    r.add_header("Authorization", "Bearer " + TOKEN)
    r.add_header("Accept", "application/vnd.github+json")
    r.add_header("X-GitHub-Api-Version", "2022-11-28")
    if body is not None:
        r.add_header("Content-Type", ctype)
    try:
        with _opener().open(r, timeout=timeout) as resp:
            txt = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(txt) if txt.strip() else {})
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(txt)
        except Exception:
            return e.code, {"_raw": txt}
    except Exception as e:
        return 0, {"_raw": f"{type(e).__name__}: {e}"}


def list_src():
    out, page = [], 1
    while True:
        st, d = req("GET", f"{API}/repos/{SRC}/releases?per_page=100&page={page}")
        if st != 200:
            sys.exit(f"list {SRC} failed {st}: {str(d)[:300]}")
        if not d:
            break
        out += d
        if len(d) < 100:
            break
        page += 1
    return out


def dst_release(tag):
    st, d = req("GET", f"{API}/repos/{DST}/releases/tags/{urllib.parse.quote(tag)}")
    return d if st == 200 else None


def create_dst(rel):
    payload = {
        "tag_name": rel["tag_name"],
        "name": rel.get("name") or rel["tag_name"],
        "body": rel.get("body") or "",
        "draft": False,
        "prerelease": bool(rel.get("prerelease")),
    }
    st, d = req("POST", f"{API}/repos/{DST}/releases", payload)
    if st not in (200, 201):
        print(f"  !! create {rel['tag_name']} failed {st}: {str(d)[:300]}")
        return None
    print(f"  release {rel['tag_name']} created (id={d['id']}, pre={payload['prerelease']})")
    return d


def download_asset(asset, dest_path):
    """Download a release asset through the API (handles the 302 to S3)."""
    url = f"{API}/repos/{SRC}/releases/assets/{asset['id']}"
    r = urllib.request.Request(url, method="GET")
    r.add_header("Authorization", "Bearer " + TOKEN)
    r.add_header("Accept", "application/octet-stream")
    try:
        with _opener(redirect=False).open(r, timeout=180) as resp:
            data = resp.read()
    except urllib.error.HTTPError as e:
        if e.code not in (301, 302, 303, 307, 308):
            raise RuntimeError(f"download {asset['name']} failed {e.code}")
        loc = e.headers.get("Location")
        if not loc:
            raise RuntimeError(f"download {asset['name']} no Location on {e.code}")
        # signed URL: must NOT carry Authorization
        with _opener().open(urllib.request.Request(loc), timeout=600) as resp:
            data = resp.read()
    with open(dest_path, "wb") as f:
        f.write(data)
    return len(data)


def upload_asset(rel, path, fname):
    size = os.path.getsize(path)
    url = (f"https://uploads.github.com/repos/{DST}/releases/{rel['id']}"
           f"/assets?name={urllib.parse.quote(fname)}")
    with open(path, "rb") as f:
        blob = f.read()
    st, d = 0, {}
    for attempt in range(1, 4):
        st, d = req("POST", url, blob, ctype="application/vnd.android.package-archive",
                    raw=True, timeout=600)
        if st in (200, 201):
            print(f"  asset {fname} uploaded ({size/1048576:.2f} MB, state={d.get('state')})")
            return True
        print(f"  .. upload {fname} attempt {attempt} failed {st}: {str(d)[:160]}")
        time.sleep(3 * attempt)
    return False


def sync_one(src_rel, apply):
    tag = src_rel["tag_name"]
    assets = src_rel.get("assets", [])
    cur = dst_release(tag)
    have = {a["name"] for a in (cur or {}).get("assets", [])}
    todo = [a for a in assets if a["name"] not in have]
    label = f"{tag:<16} assets={len(assets)} missing={len(todo)}"
    if cur and not todo:
        print(f"[skip] {label}  (already complete)")
        return True, 0
    print(f"[{'sync' if apply else 'plan'}] {label}")
    if not apply:
        return True, len(todo)
    rel = cur or create_dst(src_rel)
    if not rel:
        return False, 0
    ok = True
    os.makedirs(TMP, exist_ok=True)
    for a in todo:
        tmp = os.path.join(TMP, a["name"])
        try:
            n = download_asset(a, tmp)
            if n != a["size"]:
                print(f"  !! {a['name']} size mismatch {n} != {a['size']}")
            if not upload_asset(rel, tmp, a["name"]):
                ok = False
        except Exception as e:
            print(f"  !! {a['name']}: {type(e).__name__}: {e}")
            ok = False
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
        time.sleep(1.0)
    return ok, len(todo)


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "plan"
    apply = mode == "apply"
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]

    rels = list_src()
    # Create in ascending version order, prereleases last, so the newest stable
    # release gets the newest created_at and GitHub tags it as "Latest".
    def key(r):
        import re
        m = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", r["tag_name"])
        ver = (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else (0, 0, 0)
        return (1 if r.get("prerelease") else 0, ver)
    rels.sort(key=key)

    if only:
        rels = [r for r in rels if r["tag_name"] == only]
        if not rels:
            sys.exit(f"tag {only} not found in {SRC}")

    print(f"source {SRC}: {len(rels)} releases -> {DST}\n")
    okc, fail = 0, []
    for r in rels:
        try:
            ok, _ = sync_one(r, apply)
        except Exception as e:
            print(f"  !! {r['tag_name']}: {type(e).__name__}: {e}")
            ok = False
        if ok:
            okc += 1
        else:
            fail.append(r["tag_name"])
        time.sleep(0.8)
    print(f"\ndone: ok={okc} fail={fail or 'none'}")
    return 0 if not fail else 1


if __name__ == "__main__":
    sys.exit(main())
