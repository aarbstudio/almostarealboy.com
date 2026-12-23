#!/usr/bin/env python3
"""A show's YouTube playlist, through Upload-Post: list | cover | create.

  playlist.py list PROFILE
  playlist.py cover COVER.jpg --out playlist_cover.jpg      a square 1280x1280 cover made from an episode cover
  playlist.py create PROFILE --title "Show" [--description TEXT] [--cover playlist_cover.jpg] [--approve CODE]

create prints a plan and a code first; it writes to the channel only with that code. It never makes a second playlist with the
same title. A new playlist is public at once, so create it when the show may be known. Put its id in series.json as
youtube_playlist_id and every episode joins it on upload.
"""
import argparse, hashlib, os, sys
from pathlib import Path
import requests
sys.path.insert(0, str(Path(__file__).parent))
from upload_release import API, headers
U = f"{API}/uploadposts/youtube/playlists"
TOP = .04  # where the square starts, as a share of the cover's height
class No(Exception): pass

def call(m, u, **k):
    try: g = requests.request(m, u, headers=headers(), timeout=90, allow_redirects=False, **k)
    except requests.RequestException as e: raise No(f"no answer ({type(e).__name__})")
    try: j = g.json()
    except ValueError: j = {}
    if g.status_code >= 300 or not isinstance(j, dict) or j.get("success") is False: raise No(f"{g.status_code} {str((j or {}).get('message') or '')[:160]}".strip())
    return j

def playlists(profile):
    return [{"id": x["id"], "title": (x.get("snippet") or {}).get("title") or "Untitled", "n": (x.get("contentDetails") or {}).get("itemCount")} for x in call("GET", U, params={"user": profile}).get("items", [])]
def named(rows, title): return next((x for x in rows if x["title"].strip().lower() == title.strip().lower()), None)

def square(src, out):
    """YouTube wants a playlist image to be square. This keeps the show title and the faces and leaves out the episode badge and line."""
    from PIL import Image
    im = Image.open(src).convert("RGB"); w = im.width; t = round(im.height*TOP)
    im.crop((0, t, w, t+w)).resize((1280, 1280), Image.LANCZOS).save(out, "JPEG", quality=92); return out

def create(profile, title, description="", cover=None):
    """Returns (playlist id, a note or None). An existing playlist with this title is used instead of making another."""
    have = named(playlists(profile), title)
    if have: return have["id"], None
    j = call("POST", U, json={"user": profile, "title": title.strip()[:150], "description": description[:5000], "privacy_status": "public"})
    pid = next((x["id"] for x in (j.get("playlist"), j.get("item"), j.get("data"), *(j.get("items") or []), j) if isinstance(x, dict) and x.get("id")), None) or j.get("playlist_id") or (named(playlists(profile), title) or {}).get("id")
    if not pid: raise No("the playlist was asked for, but no id came back")
    if cover:
        try:
            with open(cover, "rb") as f: call("POST", f"{U}/{pid}/image", data={"user": profile}, files={"image": ("cover.jpg", f, "image/jpeg")})
        except No as e: return pid, f"The playlist was made, but its cover was not accepted ({e}). Add it in YouTube Studio."
    return pid, None

def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter); p.add_argument("cmd", choices=["list", "cover", "create"]); p.add_argument("what")
    p.add_argument("--title"); p.add_argument("--description", default=""); p.add_argument("--cover"); p.add_argument("--out"); p.add_argument("--approve"); a = p.parse_args()
    try:
        if a.cmd == "cover": print(square(a.what, a.out or "playlist_cover.jpg")); return
        rows = playlists(a.what)
        if a.cmd == "list":
            for x in rows: print(f"{x['id']}  {x['title']}")
            return
        if not a.title: sys.exit("Give it a --title.")
        if named(rows, a.title): print("It already exists:", named(rows, a.title)["id"]); return
        code = hashlib.sha256(repr((a.what, a.title, a.description, Path(a.cover).read_bytes() if a.cover else b"")).encode()).hexdigest()[:8]
        print(f"New PUBLIC playlist on {a.what}'s YouTube channel\n  title: {a.title}\n  description: {a.description or '(none)'}\n  cover: {a.cover or '(none)'}")
        if a.approve != code: print(f"Nothing has been made. Approval code: {code}"); return
        pid, note = create(a.what, a.title, a.description, a.cover); print("Made:", pid, note or "")
    except No as e: sys.exit(f"YouTube playlists: {e}")
if __name__ == "__main__": main()
