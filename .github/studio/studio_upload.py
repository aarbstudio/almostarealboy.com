#!/usr/bin/env python3
"""Runs on GitHub when the owner confirms an upload from the locked studio. The request is an issue whose text only this job
can open. Its log is public, so nothing about the episode is ever printed; details go to the locked uploads.json.

Order that matters: who asked, how old, seen before, every check, the record saved, and only then the upload.
"""
import base64, hashlib, json, os, re, subprocess, sys, tempfile, time, zlib
from datetime import datetime, timezone
from pathlib import Path
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
H = Path(__file__).resolve().parent; sys.path.insert(0, str(H))
from seal import job_open, seal_json, state
REPO, KEY, TITLE, BR = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("UPLOAD_POST_API_KEY", ""), "Studio upload", "studio-uploads"
run = lambda *c, **k: subprocess.run(c, capture_output=True, **k)
def git(*c, **k):
    r = run("git", *c, **k)
    if r.returncode: raise RuntimeError("git")
    return r.stdout
def gh(*c):
    r = run("gh", "api", *c)
    if r.returncode: raise RuntimeError("github")
    return json.loads(r.stdout or b"null")

class Stop(Exception): pass

def load():
    if not git("ls-remote", "origin", f"refs/heads/{BR}").strip(): return {"ledger": {}, "log": []}
    git("fetch", "-q", "--depth", "1", "origin", BR); return json.loads(state(KEY, git("show", "FETCH_HEAD:uploads.bin"), True))

def save(st):
    st["log"] = st["log"][-80:]; cfg = json.loads(Path("backlog/config.json").read_text()); tree = b""
    for n, b in (("uploads.bin", state(KEY, json.dumps(st).encode())), ("uploads.json", seal_json(cfg, json.dumps(st["log"], ensure_ascii=False).encode()).encode())):
        tree += f"100644 blob {git('hash-object', '-w', '--stdin', input=b).decode().strip()}\t{n}\n".encode()
    t = git("mktree", input=tree).decode().strip()
    c = git("-c", "user.name=studio-upload", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com", "commit-tree", t, "-m", "Encrypted record").decode().strip()
    git("push", "-qf", "origin", f"{c}:refs/heads/{BR}")

def files(q, d):
    git("fetch", "-q", "--depth", "1", "origin", "studio-files"); out = {}
    for k, n in (("video", "episode.mp4"), ("cover", "cover.jpg"), ("coverIg", "cover_instagram.jpg")):
        x = q["files"].get(k)
        if not x: continue
        if not re.fullmatch(r"[0-9a-f]{32}\.bin", x["f"]): raise Stop("The request names an unexpected file.")
        b = git("show", f"FETCH_HEAD:{x['f']}"); b = AESGCM(bytes.fromhex(x["k"])).decrypt(b[:12], b[12:], None)
        if hashlib.sha256(b).hexdigest() != x["sha"]: raise Stop("A file is not the one you previewed.")
        (d/n).write_bytes(b); out[k] = n
    return out

def one(q, st, rec):
    if not re.fullmatch(r"[a-z0-9-]{1,40}", q["show"]) or not set(q["p"]) <= {"youtube", "tiktok", "instagram", "facebook"} or not q["p"]: raise Stop("The request is not complete.")
    with tempfile.TemporaryDirectory() as t:
        t = Path(t); d = t/"ep"; d.mkdir(); f = files(q, d); lp = t/"ledger.json"
        P = {x: {k: v for k, v in c.items() if k in ("title", "description", "caption", "cover_ms")} for x, c in q["p"].items()}
        if "instagram" in P and "coverIg" in f: P["instagram"]["cover"] = f["coverIg"]
        (t/"series.json").write_text(json.dumps({"series": q["showName"], "upload_profile": q["channel"], "timezone": "UTC", "channels": q["handles"]}), encoding="utf-8")
        (d/"release.json").write_text(json.dumps({"episode": q["n"], "season": q["season"], "ai_generated": q["ai"], "made_for_kids": q["kids"], "video": f["video"], "cover": f["cover"], "release_at": q["when"], "platforms": P}), encoding="utf-8")
        lp.write_text(json.dumps(st["ledger"].get(q["show"], {})), encoding="utf-8")
        from upload_release import load as rl, stamp
        r, s, root, *_ = rl(d/"release.json"); (d/"preview.json").write_text(json.dumps({"stamp": stamp(r, s, root)}))
        led0 = json.loads(lp.read_text())
        if any(f"s{q['season']}e{q['n']}:{x}" in led0 for x in P): raise Stop("This episode was already sent to one of those platforms, so nothing was sent again.")
        u = [sys.executable, str(H/"upload_release.py")]
        a = run(*u, "plan", str(d/"release.json"), "--no-proof", text=True); m = re.search(r"Approval code: (\w{8})", a.stdout)
        if a.returncode or not m:
            why = [x[17:].strip() for x in a.stdout.splitlines() if x.startswith("FAIL")] + re.findall(r"^BLOCKED: (?!fix the)(.+)$", a.stderr, re.M)
            raise Stop("; ".join(why)[:600] or "The final check could not finish.")
        # the record goes out first: if this job dies halfway, nothing is ever sent twice
        rec["state"] = "sending"; mark = {f"s{q['season']}e{q['n']}:{x}": {"state": "unknown", "attempt": 1, "text": "", "release_at": q["when"]} for x in P}
        st["ledger"][q["show"]] = {**led0, **mark}; save(st)
        w = q.get("pl") or {}
        if "youtube" in P and w:  # a playlist problem never stops the episode
            import playlist as pl
            try:
                if w.get("new"): pid, note = pl.create(q["channel"], str(w["new"]), str(w.get("about") or ""), pl.square(d/f["cover"], t/"pl.jpg"))
                else: pid, note = w.get("id") if any(x["id"] == w.get("id") for x in pl.playlists(q["channel"])) else None, None
                if not pid: raise pl.No("it was not found on the channel")
                sj = t/"series.json"; sj.write_text(json.dumps({**json.loads(sj.read_text(encoding="utf-8")), "youtube_playlist_id": pid}), encoding="utf-8")
                r, s, root, *_ = rl(d/"release.json"); (d/"preview.json").write_text(json.dumps({"stamp": stamp(r, s, root)}))
                m = re.search(r"Approval code: (\w{8})", run(*u, "plan", str(d/"release.json"), "--no-proof", text=True).stdout) or m
            except (pl.No, OSError) as x: note = f"The playlist step did not work ({x}). Add the episode to it in YouTube Studio."
            if note: rec["note"] = note
        run(*u, "send", str(d/"release.json"), "--approve", m[1], text=True); led = json.loads(lp.read_text(encoding="utf-8")); st["ledger"][q["show"]] = {**led0, **mark, **led}
        for x in P:
            e = led.get(f"s{q['season']}e{q['n']}:{x}")
            rec["p"][x] = {"s": e["state"] if e else "notsent", "rid": (e or {}).get("request_id"), "job": (e or {}).get("job_id")}
            if not e: st["ledger"][q["show"]].pop(f"s{q['season']}e{q['n']}:{x}")
        if "instagram" in P:
            from studio_sync import sig
            rec["p"]["instagram"]["sig"] = sig((d/f.get("coverIg", f["cover"])).read_bytes())
        ok = [v["s"] == "accepted" for v in rec["p"].values()]; rec["state"] = "done" if all(ok) else "partly" if any(ok) else "failed"
        if not all(ok): rec["why"] = "Some platforms did not accept it. Look in Upload-Post before trying again."

def main():
    if not KEY: sys.exit("Add the UPLOAD_POST_API_KEY secret first.")
    todo = [i for i in gh(f"repos/{REPO}/issues?state=open&per_page=50&sort=created&direction=asc") if i["title"] == TITLE and "pull_request" not in i]
    st = None; bad = False
    for i in todo:
        who = i["user"]["login"]
        try: ok = who == REPO.split("/")[0] or gh(f"repos/{REPO}/collaborators/{who}/permission")["permission"] in ("admin", "write")
        except RuntimeError: ok = False
        if not ok: print("Skipped a request from someone who cannot edit this repository."); continue
        st = st or load()
        try: z = re.search(r"[A-Za-z0-9_-]{100,}", i["body"] or "")[0]; q = json.loads(zlib.decompress(job_open(KEY, base64.urlsafe_b64decode(z+"="*(-len(z) % 4))), -15))
        except Exception: q = None
        if q and any(x["id"] == q["id"] for x in st["log"]):
            for x in st["log"]:
                if x["id"] == q["id"] and x["state"] == "sending": x.update(state="unknown", why="The upload was cut off. Look in Upload-Post before trying again.")
            save(st)
        elif q:
            rec = {"id": q["id"], "ep": q["ep"], "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "when": q["when"], "state": "failed", "p": {x: {"s": "notsent"} for x in q["p"]}}; st["log"].append(rec)
            try:
                if not -120 < time.time()-q["at"]/1000 < 2700: raise Stop("The request was more than 45 minutes old. Start again from the studio.")
                one(q, st, rec)
            except Stop as e: rec["why"] = str(e)
            except Exception as e:
                print("Stopped:", type(e).__name__); bad = True; rec["why"] = "Something went wrong. " + ("Look in Upload-Post before trying again." if rec["state"] == "sending" else "Nothing was sent.")
                if rec["state"] == "sending": rec["state"] = "unknown"
            save(st)
        gh("-X", "PATCH", f"repos/{REPO}/issues/{i['number']}", "-f", "state=closed", "-f", "body=Handled. The details are in the studio." if q else "body=This request could not be opened. Nothing was sent.")
        print("Handled one request.")
    if not todo: print("Nothing to do.")
    sys.exit(bad)
if __name__ == "__main__": main()
