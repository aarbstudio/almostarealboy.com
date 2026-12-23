#!/usr/bin/env python3
"""Check an episode, cover and wording before upload. Exit 1 on any FAIL. Writes proof.png to look at."""
import hashlib, json, re, subprocess, sys, tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageStat

PLATFORMS = ("youtube", "tiktok", "instagram", "facebook")
STOP = set("the a an of for to in on and or is are with your you my i this that it he she her his ep episode".split())
def words(t): return re.findall(r"[^\W_]+(?:['’][^\W_]+)*", t.casefold())
def run(*c): return subprocess.run(c, capture_output=True, text=True, errors="replace")

def load(path):
    p = Path(path).resolve(); r = json.loads(p.read_text(encoding="utf-8")); root = p.parent
    sp = (root/r.get("series_file", "../series.json")).resolve()
    s = json.loads(sp.read_text(encoding="utf-8"))
    lp = sp.parent/"ledger.json"; led = json.loads(lp.read_text(encoding="utf-8")) if lp.exists() else {}
    return r, s, root, sp, lp, led

def wording(plat, c):
    return (c.get("title", "") + "\n" + c.get("description", "")) if plat == "youtube" else c.get("caption", "")

def cover_for(root, r, c): return root/(c.get("cover") or r.get("cover", ""))

def ident(r): return f"s{r.get('season', 1)}e{r['episode']}" if not r.get("standalone") else "v-" + re.sub(r"\W+", "-", str(r["id"]).lower())

def release_time(r, s, c):
    v = c.get("release_at", r.get("release_at"))
    if not v: return None
    d = datetime.fromisoformat(v); return d if d.tzinfo else d.replace(tzinfo=ZoneInfo(s["timezone"]))

def decode_log(v, audio, root):
    """Full decode is the slow part, so keep its result for as long as the file's bytes are the same."""
    h = hashlib.sha256()
    with open(v, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    cp = root/".check_cache.json"
    try:
        c = json.loads(cp.read_text(encoding="utf-8"))
        if c["sha256"] == h.hexdigest() and c["v"] == 1: return c["log"]
    except (OSError, ValueError, KeyError): pass
    log = run("ffmpeg", "-hide_banner", "-nostats", "-i", str(v), "-vf", "blackdetect=d=0.7:pix_th=0.08",
              *(["-af", "ebur128=peak=true:framelog=quiet,silencedetect=n=-50dB:d=2.5"] if audio else []), "-f", "null", "-").stderr
    cp.write_text(json.dumps({"v": 1, "sha256": h.hexdigest(), "log": log}), encoding="utf-8")
    return log

def check(path, proof=True):
    out = []; add = lambda lvl, what, msg: out.append((lvl, what, msg))
    r, s, root, sp, lp, led = load(path); plats = r.get("platforms", {})
    if not plats: add("FAIL", "release", "no platforms listed")
    for x in plats:
        if x not in PLATFORMS: add("FAIL", "release", f"unknown platform {x}")
    ep, sea = r.get("episode"), r.get("season", 1)
    solo = r.get("standalone") is True
    if solo:
        ep = 0
        if not str(r.get("id", "")).strip(): add("FAIL", "release", "a standalone video needs a short unique id"); r["id"] = "missing"
    elif type(ep) is not int or ep < 1: add("FAIL", "release", "episode must be a whole number"); ep = 0
    for k in ("ai_generated", "made_for_kids"):
        if not isinstance(r.get(k), bool): add("FAIL", "release", f"{k} must be stated as true or false")
    if not s.get("upload_profile") or s["upload_profile"].startswith("name-of"):
        add("WARN", "series", "upload_profile is not set; needed before sending")

    # --- video
    v = root/r.get("video", ""); dur = 0; ok = False
    if not v.is_file(): add("FAIL", "video", f"not found: {v}")
    else:
        j = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(v)).stdout or "{}")
        vs = next((x for x in j.get("streams", []) if x["codec_type"] == "video"), None)
        au = next((x for x in j.get("streams", []) if x["codec_type"] == "audio"), None)
        if not vs: add("FAIL", "video", "no picture could be read")
        else:
            ok = True; dur = float(j["format"]["duration"]); w, h = vs["width"], vs["height"]
            rot = next((abs(int(x.get("rotation", 0))) for x in vs.get("side_data_list", []) if "rotation" in x), 0)
            if rot in (90, 270): w, h = h, w
            if abs(w/h - 9/16) > .01: add("FAIL", "video", f"{w}x{h} is not 9:16")
            if w < 720: add("FAIL", "video", f"{w}x{h} is too soft for upload; upscale to 1080x1920")
            elif w < 1080: add("WARN", "video", f"{w}x{h}; 1080x1920 is the standard")
            if vs["codec_name"] != "h264" or vs.get("pix_fmt") not in ("yuv420p", "yuvj420p"):
                add("FAIL", "video", f"{vs['codec_name']}/{vs.get('pix_fmt')}; export H.264 yuv420p so every platform accepts it")
            n, dd = map(int, vs["avg_frame_rate"].split("/")); fps = n/dd if dd else 0
            if not 23 <= fps <= 60: add("FAIL", "video", f"{fps:.2f} frames per second; needs 23-60")
            mb = v.stat().st_size/1e6
            if mb > 300 and "instagram" in plats: add("FAIL", "video", f"{mb:.0f} MB; Instagram stops at 300")
            if dur < 3: add("FAIL", "length", f"{dur:.1f} s is under every platform's minimum")
            if dur > 180 and "youtube" in plats: add("FAIL", "length", f"{dur:.1f} s; a YouTube Shorts series stops at 180")
            if dur < 61 and "tiktok" in plats: add("WARN", "length", f"{dur:.1f} s; TikTok rewards need a minute or more (aim for 61+)")
            if dur > 90 and "facebook" in plats: add("WARN", "length", f"{dur:.1f} s; Facebook will post it as a normal video, not a Reel (limit 90)")
            if not au: add("FAIL", "sound", "no sound track")
            else:
                if au["codec_name"] != "aac": add("WARN", "sound", f"{au['codec_name']}; AAC is safest")
                gap = abs(float(vs.get("duration", dur)) - float(au.get("duration", dur)))
                if gap > .15: add("WARN", "sound", f"picture and sound lengths differ by {gap:.2f} s; check the ending and lip sync")
            log = decode_log(v, bool(au), root)
            if "Error while decoding" in log or "Invalid data" in log: add("FAIL", "video", "damaged frames found; export again")
            for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", log):
                if float(a) < .1: add("FAIL", "video", f"opens on black for {float(b):.1f} s; the first frame has to stop the swipe")
                elif float(b) < dur-.3: add("WARN", "video", f"black from {float(a):.1f} to {float(b):.1f} s; is that intended?")
            if au:
                tail = log[log.rfind("Summary:"):]
                m, pk = re.search(r"I:\s+(-?[\d.]+|-inf) LUFS", tail), re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", tail)
                if m:
                    L = float(m[1])
                    if L < -50: add("FAIL", "sound", "the sound track is silent")
                    elif not -18 <= L <= -11: add("WARN", "sound", f"loudness {L:.1f} LUFS; about -14 sits level with other videos")
                if pk and float(pk[1]) > -.1: add("WARN", "sound", f"peaks at {float(pk[1]):.1f} dB; may crackle")
                for a in re.findall(r"silence_start: ([\d.]+)", log): add("WARN", "sound", f"over 2.5 s of silence from {float(a):.1f} s")

    # --- cover
    cv = root/r.get("cover", ""); cover_text = ""
    if not cv.is_file(): add("FAIL", "cover", f"not found: {cv}"); cv = None
    else:
        im = Image.open(cv)
        if im.format != "JPEG": add("FAIL", "cover", f"{im.format}; Instagram needs JPEG")
        if im.size != (1080, 1920): add("FAIL", "cover", f"{im.width}x{im.height}; needs 1080x1920")
        if cv.stat().st_size > 2_000_000: add("FAIL", "cover", "over 2 MB, YouTube's documented limit in older guidance")
        if ImageStat.Stat(im.convert("L").resize((120, 213))).stddev[0] < 28: add("WARN", "cover", "low contrast at phone size; it may look flat")
        side = cv.with_suffix(".json")
        if side.exists():
            c = json.loads(side.read_text()); cover_text = c["text"]
            if c["bytes"] != cv.stat().st_size: add("WARN", "cover", "cover was edited after make_cover.py; its text facts may be stale")
            if not solo and c["episode"] != ep: add("FAIL", "cover", f"cover says EP {c['episode']}, release says {ep}")
            if c["contrast"] < 4.5: add("WARN", "cover", f"text contrast {c['contrast']}:1 against the art; 4.5 or more reads safely")
            if c["low_res_art"]: add("WARN", "cover", "art was enlarged; look for softness")
        else: add("WARN", "cover", "not made with make_cover.py, so text size and safe area are unchecked")
        rv = root/"cover_review.json"
        q = json.loads(rv.read_text(encoding="utf-8")) if rv.exists() else None
        if not q or q["cover_sha256"] != hashlib.sha256(cv.read_bytes()).hexdigest(): add("WARN", "cover", "this cover has not been rated yet; use rate_cover.py")
        else:
            if q["verdict"] != "keep": add("WARN", "cover", f"rated {q['total']}/100, {q['verdict']}: {q['fix']}")
            if q["truth"] == "no": add("FAIL", "cover", "it shows something the episode does not deliver")

    for plat, c in plats.items():
        if plat not in PLATFORMS or not c.get("cover"): continue
        q = cover_for(root, r, c)
        if plat not in ("youtube", "instagram"): add("WARN", plat, "its own cover file is not used there; only YouTube and Instagram take one")
        elif not q.is_file(): add("FAIL", plat, f"cover not found: {q}")
        else:
            im = Image.open(q)
            if im.format != "JPEG" or im.size != (1080, 1920): add("FAIL", plat, f"its cover is {im.format} {im.width}x{im.height}; needs a 1080x1920 JPEG")
            if q.stat().st_size > 2_000_000: add("FAIL", plat, "its cover is over 2 MB")

    siblings = set()
    for f in sp.parent.glob("*/release.json"):
        try: o = json.loads(f.read_text(encoding="utf-8")); siblings.add((o.get("season", 1), o.get("episode")))
        except ValueError: pass

    # --- words
    for plat, c in plats.items():
        if plat not in PLATFORMS: continue
        t = wording(plat, c); head = c.get("title", "") if plat == "youtube" else t
        if not head.strip(): add("FAIL", plat, "title or caption is empty"); continue
        if re.search(r"\b(TODO|TBD|lorem ipsum)\b|\[[^\]]*\]|\{[^}]*\}", t, re.I): add("FAIL", plat, "leftover placeholder in the text")
        if not solo and not re.search(rf"\b(ep(isode)?\.?\s*0*{ep}|s\d+e0*{ep})\b", t, re.I): add("FAIL", plat, f"does not say this is episode {ep}")
        other = {int(x) for x in re.findall(r"\bep(?:isode)?\.?\s*(\d+)", head, re.I)} - {ep}
        if other and not solo: add("WARN", plat, f"also mentions episode {sorted(other)}")
        tags = re.findall(r"#\w+", t)
        if plat == "youtube":
            if len(head) > 100 or re.search(r"[<>]", t): add("FAIL", plat, "title over 100 characters, or text contains < or >")
            if len(c.get("description", "")) > 5000: add("FAIL", plat, "description over 5,000 characters")
            if len(",".join(c.get("tags", []))) > 500: add("FAIL", plat, "tags over 500 characters")
            if len(head) > 40: add("WARN", plat, f'a phone shows roughly "{head[:40]}..."; is the hook in there?')
        else:
            if len(t) > 2200: add("FAIL", plat, "caption over 2,200 characters")
            if len(tags) > 5: add("WARN", plat, f"{len(tags)} hashtags; 3-5 specific ones are enough")
        if head.isupper(): add("WARN", plat, "all capitals reads as spam")
        for o in PLATFORMS:
            if o != plat and re.search(rf"\b{o}\b", t, re.I): add("WARN", plat, f"mentions {o}")
        shared = (set(words(cover_text)) & set(words(head))) - STOP
        if plat == "youtube" and shared: add("WARN", "cover", f"repeats the title: {', '.join(sorted(shared))}")
        if plat == "tiktok" and ok:
            ms = c.get("cover_ms")
            if ms is None: add("WARN", plat, "cover_ms not set; TikTok will pick an early frame")
            elif not 0 <= ms < dur*1000: add("FAIL", plat, "cover_ms is outside the video")
        try:
            d = release_time(r, s, c)
            if not d: add("FAIL", plat, "no release_at")
            elif d < datetime.now(d.tzinfo)+timedelta(minutes=10): add("FAIL", plat, f"release time {d:%Y-%m-%d %H:%M} is past or under 10 minutes away")
            elif plat == "youtube" and d < datetime.now(d.tzinfo)+timedelta(hours=2): add("WARN", plat, "under 2 hours to release; HD processing and copyright checks may not be finished")
            elif d > datetime.now(d.tzinfo)+timedelta(days=365): add("FAIL", plat, "over a year ahead")
        except Exception as e: add("FAIL", plat, f"bad release time or timezone: {e}"); d = None
        key = f"{ident(r) if solo or ep else '?'}:{plat}"
        for k, x in led.items():
            m = re.fullmatch(r"s(\d+)e(\d+):(\w+)", k)
            if k == key or not k.endswith(":"+plat): continue
            if x.get("text") == t: add("FAIL", plat, f"same wording as {k}")
            if not m or solo: continue
            if d and x.get("release_at"):
                od = datetime.fromisoformat(x["release_at"]); a, b = (int(m[1]), int(m[2])), (sea, ep)
                if (a < b and od >= d) or (a > b and od <= d): add("FAIL", plat, f"would go out in the wrong order with {k.split(':')[0]}")
        if ep > 1 and f"s{sea}e{ep-1}:{plat}" not in led and (sea, ep-1) not in siblings: add("WARN", plat, f"episode {ep-1} is not in this ledger; was it posted another way?")
    caps = [wording(p, plats[p]) for p in ("tiktok", "instagram", "facebook") if p in plats]
    if len(caps) > 1 and len(set(caps)) == 1: add("WARN", "words", "same caption on every platform")

    if proof and ok and cv:
        ig = cover_for(root, r, plats.get("instagram", {}))
        make_proof(v, dur, cv, root/"proof.png", ig if ig.is_file() else cv); add("LOOK", "proof", str(root/"proof.png"))
    return out

def probe_basic(v):
    """Size and length only, for a cut that has no release.json yet."""
    j = json.loads(run("ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(v)).stdout or "{}")
    vs = next((x for x in j.get("streams", []) if x["codec_type"] == "video"), None)
    if not vs: return [("FAIL", "video", "no video in this file")]
    w, h, d, out = vs["width"], vs["height"], float(j["format"]["duration"]), []
    if w < 720: out.append(("FAIL", "video", f"{w}x{h} is too soft for upload; upscale to 1080x1920"))
    if abs(w/h-9/16) > .01: out.append(("FAIL", "video", f"{w}x{h} is not vertical 9:16"))
    if not any(x["codec_type"] == "audio" for x in j["streams"]): out.append(("FAIL", "sound", "no sound track"))
    if d > 180: out.append(("FAIL", "length", f"{d:.1f} s; a YouTube Shorts series stops at 180"))
    if d < 61: out.append(("WARN", "length", f"{d:.1f} s; TikTok rewards need a minute or more"))
    return out + [("WARN", "wording", "titles and captions are not written yet, so the full check has not run")]

def make_proof(v, dur, cv, dest, ig):
    f = next((ImageFont.truetype(p, 20) for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",) if Path(p).exists()), ImageFont.load_default())
    sheet = Image.new("RGB", (1400, 1240), "#181818"); d = ImageDraw.Draw(sheet)
    lab = lambda x, y, t: d.text((x, y), t, font=f, fill="white")
    c = Image.open(cv).convert("RGB")
    lab(20, 12, "Cover"); sheet.paste(c.resize((315, 560)), (20, 44))
    lab(360, 12, "Instagram grid crop"); sheet.paste(ImageOps.fit(Image.open(ig).convert("RGB"), (330, 440)), (360, 44))
    lab(720, 12, "Phone size"); sheet.paste(c.resize((120, 213), Image.LANCZOS), (720, 44))
    lab(720, 270, "Smallest"); sheet.paste(c.resize((68, 120), Image.LANCZOS), (720, 302))
    with tempfile.TemporaryDirectory() as t:
        def grab(sec, w, h):
            o = Path(t)/"f.png"; o.unlink(missing_ok=True)
            run("ffmpeg", "-y", "-v", "error", "-ss", f"{sec:.3f}", "-i", str(v), "-frames:v", "1", str(o))
            return ImageOps.fit(Image.open(o).convert("RGB"), (w, h)) if o.exists() else Image.new("RGB", (w, h), "red")
        lab(1000, 12, "Opening frame"); sheet.paste(grab(0, 315, 560), (1000, 44))
        for i in range(16):
            sec = max(0, dur-.1)*i/15; x, y = 20+(i % 8)*171, 640+(i//8)*300
            sheet.paste(grab(sec, 150, 267), (x, y+24)); lab(x, y, f"{sec:.1f}s")
    sheet.save(dest)

if __name__ == "__main__":
    if len(sys.argv) != 2: sys.exit("usage: check_release.py path/to/release.json")
    res = check(sys.argv[1])
    for l, a, m in sorted(res, key=lambda x: ("FAIL", "WARN", "LOOK").index(x[0])): print(f"{l:4}  {a:9}  {m}")
    bad = sum(x[0] == "FAIL" for x in res); print(f"\n{'BLOCKED: '+str(bad)+' to fix' if bad else 'Passed the automatic checks. Now look at the proof image.'}")
    sys.exit(bool(bad))
