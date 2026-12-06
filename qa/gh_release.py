#!/usr/bin/env python3
"""Create GitHub releases and upload APK assets.

Token: env GH_TOKEN (repo scope admin).
Usage:
  python gh_release.py one <tag> <apk> <name> [body_file]
  python gh_release.py batch
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
import urllib.error

REPO = "Cogmint/dorm-sign"
API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dorm-app", "dist-apk")

TOKEN = os.environ.get("GH_TOKEN", "").strip()
if not TOKEN:
    sys.exit("GH_TOKEN missing")


def req(method, url, data=None, ctype="application/json", raw=False):
    body = None
    if data is not None:
        body = data if raw else json.dumps(data).encode()
    r = urllib.request.Request(url, data=body, method=method)
    r.add_header("Authorization", "Bearer " + TOKEN)
    r.add_header("Accept", "application/vnd.github+json")
    r.add_header("X-GitHub-Api-Version", "2022-11-28")
    if body is not None:
        r.add_header("Content-Type", ctype)
    # bypass local proxy
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(r, timeout=180) as resp:
            txt = resp.read().decode("utf-8", "replace")
            return resp.status, (json.loads(txt) if txt.strip() else {})
    except urllib.error.HTTPError as e:
        txt = e.read().decode("utf-8", "replace")
        return e.code, {"_raw": txt}


def existing(tag):
    st, d = req("GET", f"{API}/repos/{REPO}/releases/tags/{tag}")
    return d if st == 200 else None


def ensure_release(tag, name, body):
    cur = existing(tag)
    if cur:
        print(f"  release {tag} exists (id={cur['id']}), skip create")
        return cur
    pre = os.environ.get("GH_PRERELEASE", "").strip() == "1"
    st, d = req("POST", f"{API}/repos/{REPO}/releases", {
        "tag_name": tag,
        "name": name,
        "body": body,
        "draft": False,
        "prerelease": pre,
    })
    if st not in (200, 201):
        print(f"  !! create {tag} failed {st}: {d.get('_raw', d)[:300]}")
        return None
    print(f"  release {tag} created (id={d['id']})")
    return d


def upload_asset(rel, apk_path):
    fname = os.path.basename(apk_path)
    for a in rel.get("assets", []):
        if a["name"] == fname:
            print(f"  asset {fname} already present, skip")
            return True
    size = os.path.getsize(apk_path)
    url = f"https://uploads.github.com/repos/{REPO}/releases/{rel['id']}/assets?name={urllib.parse.quote(fname)}"
    with open(apk_path, "rb") as f:
        blob = f.read()
    st, d = None, None
    for attempt in range(1, 4):
        try:
            st, d = req("POST", url, blob, ctype="application/vnd.android.package-archive", raw=True)
            break
        except Exception as e:
            print(f"  .. upload {fname} attempt {attempt} failed: {type(e).__name__}: {e}")
            st, d = 0, {"_raw": str(e)}
            time.sleep(3 * attempt)
    if st not in (200, 201):
        print(f"  !! upload {fname} failed {st}: {str(d)[:300]}")
        return False
    print(f"  asset {fname} uploaded ({size/1048576:.2f} MB, state={d.get('state')})")
    return True


def apk_for(ver):
    cand = os.path.join(DIST, f"dorm-sign-{ver}-release.apk")
    if os.path.exists(cand):
        return cand
    import glob
    hits = sorted(glob.glob(os.path.join(DIST, "archive", f"dorm-sign-{ver}-release*.apk")))
    return hits[0] if hits else None


def body_for(ver):
    lines = [f"晚寝通 {ver}", ""]
    return "\n".join(lines)


def do_one(tag, apk, name, body_file=None):
    body = body_for(tag)
    if body_file and os.path.exists(body_file):
        body = open(body_file, encoding="utf-8").read()
    rel = ensure_release(tag, name, body)
    if not rel:
        return False
    if apk and os.path.exists(apk):
        return upload_asset(rel, apk)
    print("  no apk to upload")
    return True


def do_batch():
    vers = [f"2.0.{i}" for i in range(8, 25)]
    ok, fail = 0, []
    for v in vers:
        apk = apk_for(v)
        print(f"[{v}] apk={os.path.basename(apk) if apk else 'MISSING'}")
        if not apk:
            fail.append((v, "no apk"))
            continue
        if do_one(f"v{v}", apk, f"更新v{v}版本"):
            ok += 1
        else:
            fail.append((v, "api error"))
        time.sleep(1.5)
    print(f"\nbatch done: ok={ok} fail={fail}")


if __name__ == "__main__":
    import urllib.parse
    if len(sys.argv) >= 2 and sys.argv[1] == "batch":
        do_batch()
    elif len(sys.argv) >= 5:
        ok = do_one(sys.argv[2], sys.argv[3], sys.argv[4], sys.argv[5] if len(sys.argv) > 5 else None)
        sys.exit(0 if ok else 1)
    else:
        sys.exit("usage: gh_release.py one <tag> <apk> <name> [body_file] | batch")
