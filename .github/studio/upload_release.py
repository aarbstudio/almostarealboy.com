#!/usr/bin/env python3
"""plan | send | status | results for one release.json, through Upload-Post.

send needs the approval code that plan printed. One request per platform, so one failure cannot affect the
others. The ledger is written before each request: an unclear outcome is never retried automatically.
"""
import argparse, hashlib, json, os, sys
from pathlib import Path
from datetime import timezone
import requests
sys.path.insert(0, str(Path(__file__).parent))
from check_release import check, cover_for, ident, load, release_time, wording

API = "https://api.upload-post.com/api"
if os.environ.get("UPLOAD_POST_TEST_PORT"): API = f"http://127.0.0.1:{int(os.environ['UPLOAD_POST_TEST_PORT'])}/api"  # tests only
def headers(): return {"Authorization": "Apikey " + os.environ.get("UPLOAD_POST_API_KEY", "added-by-network-proxy")}

def sha(p): 
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def fields(plat, r, s):
    c = r["platforms"][plat]; ai = str(r["ai_generated"]).lower()
    when = release_time(r, s, c).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    f = [("user", s["upload_profile"]), ("platform[]", plat), ("async_upload", "true")]
    # YouTube: upload now, private, and let YouTube publish it. Processing and checks finish before anyone sees it.
    f.append(("youtube_publish_at" if plat == "youtube" else "scheduled_date", when))
    if plat == "youtube":
        f += [("title", c["title"]), ("description", c.get("description", "")), ("privacyStatus", "private"),
              ("categoryId", str(c.get("category_id", 24))), ("containsSyntheticMedia", ai),
              ("selfDeclaredMadeForKids", str(r["made_for_kids"]).lower())] + [("tags[]", t) for t in c.get("tags", [])]
        if s.get("youtube_playlist_id"): f.append(("youtube_playlist_id", s["youtube_playlist_id"]))
    elif plat == "tiktok":
        f += [("title", c["caption"]), ("post_mode", "DIRECT_POST"), ("privacy_level", "PUBLIC_TO_EVERYONE"), ("is_aigc", ai)]
        if c.get("cover_ms") is not None: f.append(("cover_timestamp", str(c["cover_ms"])))
    elif plat == "instagram":
        f += [("title", c["caption"]), ("media_type", "REELS"), ("share_to_feed", "true"), ("is_ai_generated", ai)]
    elif plat == "facebook":
        f += [("title", c["caption"]), ("facebook_media_type", "REELS"), ("facebook_is_ai_generated", ai)]
        if s.get("facebook_page_id"): f.append(("facebook_page_id", s["facebook_page_id"]))
    return f

def stamp(r, s, root):
    """What the offline preview showed: video, covers, wording and settings for every platform in the release."""
    P = r["platforms"]
    return hashlib.sha256(json.dumps([sha(root/r["video"]), sorted((x, sha(cover_for(root, r, P[x])), fields(x, r, s)) for x in P)]).encode()).hexdigest()

def channels(s, plats):
    """The real channel behind each platform. Profile names can be misleading, so the plan shows and locks these."""
    try: g = requests.get(f"{API}/uploadposts/users", headers=headers(), timeout=60); ps = g.json()["profiles"]
    except (requests.RequestException, ValueError, KeyError, TypeError) as err:
        sys.exit(f"\nCould not read the linked channels ({type(err).__name__}), so nothing was planned or sent.")
    p = next((x for x in ps if x["username"] == s["upload_profile"]), None)
    if not p: sys.exit(f"\nBLOCKED: no profile {s['upload_profile']}. Profiles: {', '.join(x['username'] for x in ps)}")
    acc = p.get("social_accounts") or {}; out, bad = {}, []
    for x in plats:
        a = acc.get(x) or {}
        if not isinstance(a, dict) or not a.get("handle"): bad.append(f"{x} is not linked to this profile")
        elif a.get("reauth_required"): bad.append(f"{x} needs to be reconnected in Upload-Post")
        else: out[x] = "@" + a["handle"].lstrip("@")
        want = (s.get("channels") or {}).get(x)
        if x in out and want and want.lstrip("@").lower() != out[x][1:].lower(): bad.append(f"{x} is linked to {out[x]}, but this show belongs on {want}")
    if bad: sys.exit("\nBLOCKED: " + "; ".join(bad))
    return out

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("cmd", choices=["plan", "send", "status", "results"]); p.add_argument("release")
    p.add_argument("--approve"); p.add_argument("--only", nargs="+"); p.add_argument("--no-proof", action="store_true")
    p.add_argument("--confirmed-not-posted", nargs="+", default=[], metavar="PLATFORM",
                   help="after checking the channel AND the Upload-Post dashboard, allow a failed or unknown one again")
    a = p.parse_args(); r, s, root, sp, lp, led = load(a.release)
    def save(): t = lp.with_suffix(".tmp"); t.write_text(json.dumps(led, indent=2, ensure_ascii=False), encoding="utf-8"); t.replace(lp)
    plats = [x for x in r["platforms"] if not a.only or x in a.only]; key = lambda x: f"{ident(r)}:{x}"
    if not plats: sys.exit("No matching platform in this release.")

    if a.cmd in ("status", "results"):
        for x in plats:
            e = led.get(key(x))
            if not e: print(f"{x}: not sent"); continue
            q = e.get("request_id"); j = e.get("job_id")
            if not (q or j): print(f"{x}: {e['state']} (no id came back; look at the dashboard and channel)"); continue
            if a.cmd == "results" and not q: print(f"{x}: no request id for results; look in the platform's own analytics"); continue
            try:
                u = f"{API}/uploadposts/post-analytics/{q}" if a.cmd == "results" else f"{API}/uploadposts/status"
                g = requests.get(u, headers=headers(), timeout=60, params={"platform": x} if a.cmd == "results" else ({"request_id": q} if q else {"job_id": j}))
                print(f"{x}: [{e['state']}, due {e['release_at']}] {g.status_code} {g.text[:1500]}")
            except requests.RequestException as err: print(f"{x}: could not check ({type(err).__name__})")
        return

    res = check(a.release, proof=a.cmd == "plan" and not a.no_proof); fails = [x for x in res if x[0] == "FAIL"]
    for l, w, m in res: print(f"{l:4}  {w:9}  {m}")
    if fails: sys.exit("\nBLOCKED: fix the FAIL lines first.")
    if not s.get("upload_profile") or s["upload_profile"].startswith("name-of"): sys.exit("\nSet upload_profile in series.json.")
    ch_names = channels(s, plats)
    pv = root/"preview.json"
    if not pv.exists() or json.loads(pv.read_text(encoding="utf-8")).get("stamp") != stamp(r, s, root):
        sys.exit("\nBLOCKED: no offline preview of this exact version. Run preview.py on it and show the user first.")
    v = root/r["video"]; vh = sha(v); ch = sorted((x, sha(cover_for(root, r, r["platforms"][x]))) for x in plats)
    code = hashlib.sha256(json.dumps([vh, ch, ch_names, sorted((x, fields(x, r, s)) for x in plats)]).encode()).hexdigest()[:8]
    print(f"\n{s['series']}  {ident(r)}   profile: {s['upload_profile']}")
    for x in plats:
        e = led.get(key(x)); pc = r["platforms"][x]
        cover = {"youtube": "cover image", "instagram": "cover image", "tiktok": f"frame at {pc.get('cover_ms', 'default')} ms", "facebook": "no custom cover on Reels"}[x]
        print(f"\n--- {x} {ch_names[x]}  {release_time(r, s, pc):%a %d %b %Y %H:%M %Z}  {'uploads now as private, then public' if x == 'youtube' else 'public'}, AI label {'ON' if r['ai_generated'] else 'OFF'}, {cover}" + (f"  [already {e['state']}]" if e else ""))
        print(wording(x, pc).strip())
    if a.cmd == "plan": print(f"\nNothing has been sent. Approval code: {code}"); return
    if a.approve != code: sys.exit(f"\nNot sent: the approval code does not match this exact video, cover, wording and platform list. Run plan again and show the user.")

    bad = False
    for x in plats:
        k = key(x); e = led.get(k)
        if e and not (x in a.confirmed_not_posted and e["state"] in ("failed", "unknown")):
            print(f"{x}: skipped, already {e['state']}"); bad |= e["state"] != "accepted"; continue
        n = (e or {}).get("attempt", 0)+1; pc = r["platforms"][x]
        led[k] = {"state": "unknown", "attempt": n, "text": wording(x, pc), "release_at": release_time(r, s, pc).isoformat(), "video_sha256": vh}; save()
        idem = hashlib.sha256(f"{s['upload_profile']}|{s['series']}|{k}|{vh}|{n}".encode()).hexdigest()[:40]
        with open(v, "rb") as fv, open(cover_for(root, r, pc), "rb") as fc:
            files = [("video", ("episode.mp4", fv, "video/mp4"))]
            if x == "youtube": files.append(("thumbnail", ("cover.jpg", fc, "image/jpeg")))
            if x == "instagram": files.append(("cover_image", ("cover.jpg", fc, "image/jpeg")))
            try: g = requests.post(f"{API}/upload", headers={**headers(), "Idempotency-Key": idem}, data=fields(x, r, s), files=files, timeout=900, allow_redirects=False)
            except requests.RequestException as err:
                print(f"{x}: UNKNOWN, no answer ({type(err).__name__}). Check the dashboard and channel before trying again."); bad = True; continue
        try: j = g.json()
        except ValueError: j = {}
        if not isinstance(j, dict): j = {}
        ids = {i: j[i] for i in ("request_id", "job_id") if j.get(i)}
        good = g.status_code in (200, 201, 202) and j.get("success") is not False and bool(ids)
        led[k]["state"] = "accepted" if good else "failed" if 400 <= g.status_code < 500 else "unknown"
        led[k].update(ids); save(); bad |= not good
        print(f"{x}: {led[k]['state']} {ids or ''} {'' if good else str(g.status_code)+' '+g.text[:400]}")
        if j.get("warnings"): print(f"   warnings: {j['warnings']}")
        if g.status_code in (401, 403): print("   The key or account connection was refused; stopping."); break
    print("\nAccepted means scheduled, not live. Run status after the release time.")
    sys.exit(bad)
if __name__ == "__main__": main()
