#!/usr/bin/env python3
"""Read real status and analytics from Upload-Post and write data.json for the Channel studio page. Reads only; posts nothing.

  studio_sync.py --out DIR/data.json [--prev OLD_data.json]

Then publish data.json to the studio artifact with publish_files (patch mode). --prev keeps the history of totals,
so pass the data.json that is live now. Each distinct day adds one point.
"""
import argparse, base64, io, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import urllib.error, urllib.parse, urllib.request
API = "https://api.upload-post.com/api"; H = {"Authorization": "Apikey " + os.environ.get("UPLOAD_POST_API_KEY", "added-by-network-proxy")}

if os.environ.get("UPLOAD_POST_TEST_PORT"): API = f"http://127.0.0.1:{int(os.environ['UPLOAD_POST_TEST_PORT'])}/api"  # tests only

def get(path, **q):
    for _ in range(5):  # Upload-Post allows 60 requests a minute; past that it says how long to wait
        try:
            with urllib.request.urlopen(urllib.request.Request(f"{API}/{path}?{urllib.parse.urlencode(q)}", headers=H), timeout=45) as g: return json.load(g)
        except urllib.error.HTTPError as e:
            if e.code != 429: return None
            time.sleep(min(65, int(e.headers.get("Retry-After") or 20)+1))
        except (OSError, ValueError): return None

def title(t): return re.sub(r"\s+", " ", re.sub(r"#\w+", "", (t or "").split("\n")[0])).strip()[:160] or "Untitled"
def fetch(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=45) as g: return g.read(12_000_000)

# --- is the cover on Instagram the one that was sent? A tiny grey copy of each cover is kept until the Reel is live.
SW, SH = 27, 48
def sig(b):
    from PIL import Image
    return base64.b64encode(Image.open(io.BytesIO(b)).convert("L").resize((SW, SH)).tobytes()).decode()
def same(s, b):
    """1 = the same picture, about 0 = unrelated. Instagram may hand back a centre crop, so ours is cropped to match."""
    from PIL import Image
    a = Image.frombytes("L", (SW, SH), base64.b64decode(s)); x = Image.open(io.BytesIO(b)).convert("L"); h = min(SH, round(SW*x.height/x.width))
    w = min(SW, round(SH*x.width/x.height)); l, t = (SW-w)//2, (SH-h)//2; p = list(a.crop((l, t, l+w, t+h)).getdata()); q = list(x.resize((w, h)).getdata())
    mp, mq = sum(p)/len(p), sum(q)/len(q); d = (sum((i-mp)**2 for i in p)*sum((j-mq)**2 for j in q))**.5
    return sum((i-mp)*(j-mq) for i, j in zip(p, q))/d if d else 0
def covers(old, posts, hist, sched, log):
    want = [c for c in old if not age(c["t"], 24*45)]; seen = {c["j"] for c in want}
    for x in sched:
        u = x.get("cover_preview_url") or (x.get("fields") or {}).get("cover_url")
        if "instagram" in x["platforms"] and u and x["job_id"] not in seen:
            try: want.append({"j": x["job_id"], "ch": x["profile_username"], "t": iso(x["scheduled_date"]), "title": title(x["title"]), "sig": sig(fetch(u))})
            except Exception: pass
    for r in log:
        g = r["p"].get("instagram") or {}
        for j in {g.get("job"), g.get("rid")} - {None} - seen:
            if g.get("sig"): want.append({"j": j, "ch": "", "t": r["when"], "title": "", "sig": g["sig"]})
    raw = {f"{x.get('request_id')}-{x['platform']}": x for x in hist if x["platform"] == "instagram" and x["success"]}; lib = {}
    for p in posts:
        x = raw.get(p["id"])
        if not x or age(p["t"], 24*14): continue
        c = next((c for c in want if c["j"] in (x.get("job_id"), x.get("request_id"))), None) or next((c for c in want if c["title"] and (c["ch"], c["title"]) == (p["ch"], p["title"]) and abs((when(c["t"])-when(p["t"])).total_seconds()) < 6*3600), None)
        if not c or p.get("cv") == "ok": continue
        if p["ch"] not in lib: lib[p["ch"]] = {m["id"]: m.get("thumbnail_url") for m in (get("uploadposts/media", platform="instagram", user=p["ch"], limit=50) or {}).get("media", [])}
        try: p["cv"] = "ok" if same(c["sig"], fetch(lib[p["ch"]][str(x["platform_post_id"])])) >= .8 else "bad"
        except Exception: p["cv"] = "unread" if age(p["t"], 12) else p.get("cv") or "wait"
    return want
def small(b):
    from PIL import Image
    im = Image.open(io.BytesIO(b)).convert("RGB")
    if im.width > im.height: w = im.height*9//16; im = im.crop(((im.width-w)//2, 0, (im.width+w)//2, im.height))  # YouTube pads a Short to 4:3
    im.thumbnail((120, 214)); o = io.BytesIO(); im.save(o, "JPEG", quality=68, optimize=True); return "data:image/jpeg;base64,"+base64.b64encode(o.getvalue()).decode()
def pictures(old, posts, hist, sched, ch):
    """A small copy of each post's thumbnail, by post id. Links from the platforms expire, so the picture itself is kept."""
    raw = {f"{x.get('request_id')}-{x['platform']}": x for x in hist}; ids = {p["id"] for p in posts} | {x["job_id"] for x in sched}; out = {k: v for k, v in old.items() if k in ids}; lib = {}
    need = [p for p in posts if p["id"] not in out and p["state"] != "failed"]
    want = {(p["pl"], p["ch"]) for p in need}
    with ThreadPoolExecutor(6) as pool:
        for k, m in zip(want, pool.map(lambda a: get("uploadposts/media", platform=a[0], user=a[1], limit=50), want)): lib[k] = {str(x["id"]): x.get("thumbnail_url") for x in (m or {}).get("media", [])}
        todo = [(p["id"], lib[p["pl"], p["ch"]].get(str(raw[p["id"]].get("platform_post_id")))) for p in need if p["id"] in raw]
        todo += [(x["job_id"], x.get("cover_preview_url") or (x.get("fields") or {}).get("cover_url")) for x in sched if x["job_id"] not in out]
        def one(a):
            try: return a[0], small(fetch(a[1]))
            except Exception: return a[0], None
        out.update({k: v for k, v in pool.map(one, [t for t in todo if t[1]]) if v})
    return out
when = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00"))
age = lambda s, h: bool(s) and (datetime.now(timezone.utc) - when(s)).total_seconds() > h*3600
def iso(t): return t.replace(" ", "T")[:19]+"Z" if t else None

def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("--out", required=True); a.add_argument("--prev"); a.add_argument("--uploads", help="the upload job's record, for the covers it sent"); a.add_argument("--light", action="store_true", help="posts older than 10 days are re-read once a day, to save requests"); a = a.parse_args()
    old = json.loads(Path(a.prev).read_text(encoding="utf-8")) if a.prev and Path(a.prev).exists() else {}
    had = {p["id"]: p for p in old.get("posts", []) if p["state"] == "live"}
    cvs = {p["id"]: p["cv"] for p in old.get("posts", []) if p.get("cv")}
    users = get("uploadposts/users"); hist, page = [], 1
    while True:
        h = get("uploadposts/history", limit=100, page=page)
        if h is None: sys.exit("Could not read the post history, so nothing was written.")
        hist += h["history"]; page += 1
        if len(hist) >= h.get("total", 0) or not h["history"] or page > 10: break
    sched = get("uploadposts/schedule")
    if users is None or sched is None: sys.exit("Could not read the channels or schedule, so nothing was written.")
    ch = []
    for p in users["profiles"]:
        acc = {x: v for x, v in (p.get("social_accounts") or {}).items() if isinstance(v, dict) and v.get("handle")}
        an = get(f"analytics/{p['username']}", platforms=",".join(acc)) or {}
        ch.append({"id": p["username"], "name": p.get("display_name") or p["username"],
                   "accounts": {x: {"handle": "@"+v["handle"].lstrip("@"), "followers": (an.get(x) or {}).get("followers"), "reauth": bool(v.get("reauth_required")), **({"views30": q} if (q := ((an.get(x) or {}).get("period_totals") or {}).get("views")) is not None and x == "tiktok" else {})} for x, v in acc.items()}})
    lists = [{"id": x["id"], "ch": c["id"], "title": (x.get("snippet") or {}).get("title") or "Untitled"} for c in ch if "youtube" in c["accounts"] for x in (get("uploadposts/youtube/playlists", user=c["id"]) or {}).get("items", [])] or old.get("playlists", [])
    def one(x):
        r = {"id": f"{x.get('request_id')}-{x['platform']}", "ch": x["profile_username"], "pl": x["platform"], "t": iso(x["upload_timestamp"]), "title": title(x.get("post_title")),
             "url": x.get("post_url"), "len": (x.get("prevalidation_metadata") or {}).get("duration"), "state": "sent"}
        if not x["success"]: return {**r, "state": "failed", "err": (x.get("error_message") or "No reason given")[:300]}
        o = had.get(r["id"])
        if a.light and o and age(r["t"], 240) and not age(o.get("read"), 20): return o
        q = ((get(f"uploadposts/post-analytics/{x['request_id']}", platform=x["platform"]) or {}).get("platforms") or {}).get(x["platform"]) or {}
        m = q.get("post_metrics")
        if not m: return o or ({**r, "cv": cvs[r["id"]]} if cvs.get(r["id"]) else r)  # keep the last known numbers through a failed read
        if o and o.get("cv"): r["cv"] = o["cv"]
        return {**r, "state": "live", "read": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "asof": iso(q.get("as_of")), "views": m.get("views"), "likes": m.get("likes"), "comments": m.get("comments"), "shares": m.get("shares"), "saves": m.get("saves", m.get("favorites") if x["platform"] == "tiktok" else None), "reach": m.get("reach") or (None if m.get("views") else m.get("reach")), "secs": m.get("watch_time_seconds"), "newf": m.get("new_followers"),
                "watch": m.get("average_time_watched") or m.get("avg_watch_seconds"), "full": m.get("full_video_watched_rate"), "skip": m.get("reels_skip_rate"),
                "keep": [[int(p["second"]), p["percentage"]] for p in m.get("retention") or []], "note": (m.get("warnings") or [None])[0]}
    with ThreadPoolExecutor(6) as pool: posts = list(pool.map(one, hist))
    for p in posts:  # a refused post that later went out needs no attention
        if p["state"] == "failed": p["later"] = any(q["state"] != "failed" and q["pl"] == p["pl"] and q["ch"] == p["ch"] and q["t"] > p["t"] and q["title"] == p["title"] for q in posts)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    log = json.loads(Path(a.uploads).read_text(encoding="utf-8"))["log"] if a.uploads and Path(a.uploads).exists() else []
    cov = covers(old.get("covers", []), posts, hist, sched["scheduled_posts"], log)
    pics = pictures(old.get("pics", {}), posts, hist, sched["scheduled_posts"], ch)
    snaps = [s for s in old.get("snaps", []) if s["t"][:10] != now[:10]]
    snaps.append({"t": now, "v": {f"{c['id']}:{x}": sum(p.get("views") or 0 for p in posts if p["ch"] == c["id"] and p["pl"] == x) for c in ch for x in c["accounts"]}})
    out = {"updated": now, "channels": ch, "posts": sorted(posts, key=lambda p: p["t"], reverse=True), "snaps": snaps, "covers": cov, "playlists": lists,
           "scheduled": sorted(({"id": x["job_id"], "ch": x["profile_username"], "at": iso(x["scheduled_date"]), "pls": x["platforms"], "title": title(x["title"])} for x in sched["scheduled_posts"]), key=lambda x: x["at"])}
    lines = lambda k: ",\n".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) for x in out[k])
    Path(a.out).write_text('{"updated":"'+now+'",\n'+",\n".join(f'"{k}":[\n{lines(k)}\n]' for k in ("channels", "posts", "scheduled", "snaps", "covers", "playlists"))+',\n"pics":{\n'+",\n".join(f"{json.dumps(k)}:{json.dumps(v)}" for k, v in pics.items())+"\n}}\n", encoding="utf-8")
    json.loads(Path(a.out).read_text(encoding="utf-8")); s = [p["state"] for p in posts]
    print(f"{s.count('live')} live with numbers, {s.count('sent')} sent without numbers yet, {s.count('failed')} not posted, {len(out['scheduled'])} scheduled, {len(pics)} thumbnails")
if __name__ == "__main__": main()
