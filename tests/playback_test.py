"""Playback checks: files that decode fine but may not play well — no audio in your
language, another language as the default track, HEVC 10-bit, AV1, interlaced, odd frame
rates — read from real files' streams, obeying the Settings flags, hidden by Mark OK, and
counted against releases when Re-download ranks them."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

W = Path(os.environ.get("EPID_TEST_DIR", "/tmp/epid_playback"))
if W.exists():
    shutil.rmtree(W)
os.environ.update(MEDIA_ROOT=str(W / "media"), CONFIG_DIR=str(W / "config"), CACHE_DIR=str(W / "cache"),
                  WHISPER_ENABLED="false")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import db, integrity, redownload  # noqa: E402
from app.integrity import playback_notes  # noqa: E402

ALL = "audio,hevc10,av1,interlaced,fps"
V = {"codec": "h264", "pix_fmt": "yuv420p", "fps": 23.976}


def kinds(av, flags=ALL):
    return [n["kind"] for n in playback_notes(av, flags, "en")]


# --- rules, on stream facts
eng = {"lang": "eng", "default": True}
assert kinds({"video": V, "audio": [eng]}) == []
n = playback_notes({"video": V, "audio": [{"lang": "ger", "default": True}]}, ALL, "en")
assert n and n[0]["msg"] == "no English audio (only German)", n
n = playback_notes({"video": V, "audio": [{"lang": "ger", "default": True}, {"lang": "eng", "default": False}]}, ALL, "en")
assert n[0]["msg"].startswith("default audio is German — English is audio track 2"), n
assert kinds({"video": V, "audio": [{"lang": "und", "default": True}]}) == []  # unknown language: no guess
assert kinds({"video": V, "audio": [{"lang": "ger"}, {"lang": None}]}) == []  # one track unlabelled: could be English
assert kinds({"video": V, "audio": []}) == ["audio"]
assert kinds({"video": {**V, "codec": "hevc", "pix_fmt": "yuv420p10le"}, "audio": [eng]}) == ["hevc10"]
assert kinds({"video": {**V, "codec": "hevc", "pix_fmt": "yuv420p"}, "audio": [eng]}) == []  # 8-bit HEVC is fine
assert kinds({"video": {**V, "codec": "av1"}, "audio": [eng]}) == ["av1"]
assert kinds({"video": {**V, "field_order": "tt"}, "audio": [eng]}) == ["interlaced"]
assert kinds({"video": {**V, "field_order": "progressive"}, "audio": [eng]}) == []
assert kinds({"video": {**V, "fps": 15.0}, "audio": [eng]}) == ["fps"]
assert kinds({"video": {**V, "fps": 29.97}, "audio": [eng]}) == []
# the flags in Settings decide what's flagged
assert kinds({"video": {**V, "codec": "av1", "fps": 15.0}, "audio": [{"lang": "ger"}]}, "fps") == ["fps"]
assert kinds({"video": {**V, "codec": "av1"}, "audio": [{"lang": "ger"}]}, "") == []
# your language follows Subtitle language
assert playback_notes({"video": V, "audio": [{"lang": "ger", "default": True}]}, ALL, "de") == []
print("PASS (rules)")

# --- real files: the probe reads languages, default track, 10-bit HEVC
src = W / "src"
src.mkdir(parents=True)
root = W / "media" / "tv" / "Show"
(root / "Season 1").mkdir(parents=True)


def make(name, vargs, audio):
    out = root / "Season 1" / name
    cmd = ["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=160x90:r=24:d=2"]
    for _ in audio:
        cmd += ["-f", "lavfi", "-i", "sine=d=2"]
    cmd += ["-map", "0:v"] + sum([["-map", f"{i + 1}:a"] for i in range(len(audio))], []) + vargs + ["-c:a", "aac"]
    for i, (lang, default) in enumerate(audio):
        cmd += [f"-metadata:s:a:{i}", f"language={lang}", f"-disposition:a:{i}", "default" if default else "0"]
    subprocess.run(cmd + [str(out)], check=True)
    return out


fg = make("Show - S01E01.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"], [("ger", True)])
md = make("Show - S01E02.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"], [("ger", True), ("eng", False)])
hv = make("Show - S01E03.mkv", ["-c:v", "libx265", "-pix_fmt", "yuv420p10le", "-x265-params", "log-level=none"],
          [("eng", True)])
ok = make("Show - S01E04.mkv", ["-c:v", "libx264", "-pix_fmt", "yuv420p"], [("eng", True)])

db.init()
sid = db.add_series(1, "Show", "2020", str(root), None)
series = db.get_series(sid)


class Ctx:
    def progress_file(self, f): pass
    def check_cancel(self): pass
    def log(self, *a, **k): pass
    def progress(self, *a, **k): pass
    def __getattr__(self, name): return lambda *a, **k: None


integrity.run_check(series, [fg, md, hv, ok], Ctx())
cur = integrity.current(series)
pk = {rel.split(" - ")[1][:6]: [x["kind"] for x in v["playback"]] for rel, v in cur.items()}
assert all(v["status"] == "ok" for v in cur.values()), {k: v["status"] for k, v in cur.items()}
assert pk == {"S01E01": ["audio"], "S01E02": ["audio"], "S01E03": ["hevc10"], "S01E04": []}, pk
assert "German" in cur["Season 1/Show - S01E02.mkv"]["playback"][0]["msg"]
cs = integrity.card_summary(series)
assert cs["playback"] == 3 and cs["playback_kinds"] == {"audio": 2, "hevc10": 1} and cs["bad"] == cs["warn"] == 0, cs
print("PASS (real files)")

# --- Mark OK hides the notes
integrity.accept(series, "Season 1/Show - S01E03.mkv")
assert integrity.current(series)["Season 1/Show - S01E03.mkv"]["playback"] == []
assert integrity.card_summary(series)["playback"] == 2
print("PASS (Mark OK)")

# --- results cached before playback checks existed get stream facts with a quick probe
key = integrity._key(ok)
c = integrity.cached(ok)
c.pop("av")
integrity._save(key, c)
c2 = integrity.check_file(ok)
assert c2["av"]["audio"][0]["lang"] == "eng" and "av" in integrity.cached(ok)
print("PASS (backfill of old results)")

# --- re-download: releases with playback concerns rank after clean ones
eps = [{"season": 1, "episode": 1, "title": "Pilot"}]


def rel(title, langs, guid):
    return {"title": title, "guid": guid, "indexerId": 1, "languages": [{"name": x} for x in langs],
            "mappedEpisodeInfo": [{"seasonNumber": 1, "episodeNumber": 1}], "quality": {"quality": {"name": "WEBDL-1080p"}},
            "protocol": "torrent", "age": 1, "rejections": []}


from app import config  # noqa: E402
orig = config.get_settings
config.get_settings = lambda: {**orig(), "playback_flags": ALL, "subtitle_language": "en"}
try:
    rels = [rel("Show.S01E01.1080p.WEB.x265.10bit-GRP", ["English"], "a"),
            rel("Show.S01E01.German.1080p.WEB.x264-GRP", ["German"], "b"),
            rel("Show.S01E01.1080p.WEB.x264-GRP", ["English"], "c")]
    cands = redownload.candidates(["S01E01"], rels, eps, "Show", "webdl-1080p")
    assert [c["guid"] for c in cands][0] == "c", [(c["guid"], c["playback"]) for c in cands]
    by = {c["guid"]: c["playback"] for c in cands}
    assert by["a"] == ["HEVC 10-bit"] and by["b"] == ["not English (German)"] and by["c"] == [], by
    assert cands[-1]["guid"] in ("a", "b")
    config.get_settings = lambda: {**orig(), "playback_flags": "", "subtitle_language": "en"}
    assert all(not c["playback"] for c in redownload.candidates(["S01E01"], rels, eps, "Show", "webdl-1080p"))
finally:
    config.get_settings = orig
print("PASS (re-download prefers clean releases)")
print("ALL PASS")
