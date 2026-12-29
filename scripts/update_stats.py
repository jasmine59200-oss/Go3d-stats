#!/usr/bin/env python3
"""GO3D near-real-time stats collector and forecast builder.

Scrapes public TikTok (@ymsoo_live) and YouTube (@yms_099) pages every few
minutes, appends a timestamped snapshot (Asia/Bangkok) when numbers change,
recalculates forecasts from real history, and writes data/data.json for the
GitHub Pages dashboard.

Unknown metrics stay null. On a partial TikTok or YouTube failure, last known
values are kept. Files are rewritten only when collected data actually changes.
Forecasts are derived only from stats_history.json.
X @yms_099 stays a static snapshot: public X stats require login.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DATA = os.path.join(ROOT, "data")
SOURCES = os.path.join(DATA, "sources.json")
HISTORY = os.path.join(DATA, "stats_history.json")
CAMPAGNES = os.path.join(DATA, "stats_campagnes.json")
OUT = os.path.join(DATA, "data.json")

TZ = ZoneInfo("Asia/Bangkok")
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
TT_USER = "ymsoo_live"
TT_DISPLAY = "Yms_stream"
TT_OLD_USERS = ("remake4play",)
YT_HANDLE = "yms_099"
X_HANDLE = "yms_099"
X_STATIC = {
    "handle": X_HANDLE,
    "url": f"https://x.com/{X_HANDLE}",
    "vues": 87,
    "abonnes": 0,
    "statique": True,
    "note": (
        "Stats X statiques : le dernier relevé connu est 87 vues et 0 abonné. "
        "Les statistiques X nécessitent une connexion et ne sont pas mises à jour automatiquement."
    ),
}

TAUX = 1.50
FRAIS = 0.10
SEUIL_MIN_USD = 30.0
SEUIL_VUES = int(SEUIL_MIN_USD / TAUX * 1000)  # 20 000
LIVE_GOAL = 50
HISTORY_CAP = 1000
JOB_BUDGET_SEC = 180
FETCH_TIMEOUT = 15
YTDLP_TIMEOUT = 25
DEADLINE = None

YTDLP = shutil.which("yt-dlp") or os.path.expanduser("~/.local/bin/yt-dlp")
if not os.path.exists(YTDLP):
    YTDLP = None

KNOWN_POSTS = [
    {
        "clip": "foltyn_001",
        "plateforme": "TikTok",
        "url": "https://www.tiktok.com/@ymsoo_live/video/7723660394631482642",
        "campagne": "GTA 6 x Foltyn",
    },
    {
        "clip": "foltyn_001",
        "plateforme": "YouTube",
        "url": "https://www.youtube.com/shorts/bW6-6JvghPE",
        "campagne": "GTA 6 x Foltyn",
    },
]

TITRES = {
    "foltyn_001": "Le déguisement parfait… jusqu'à l'arrestation (GTA 6, Foltyn)",
    "robrun_tuto_001": "Astuce ROB RUN : passer T3 plus vite",
    "foltyn_002": "Il venait de gagner 1 000 $, puis il braque le prêteur sur gages (GTA 6, Foltyn)",
    "caylus_001": "Chaque crash améliore sa moto dans GTA 6 (Caylus)",
    "foltyn_003": "Il braque un riche à la montre en or dans GTA 6… pour 19 $ (Foltyn)",
    "foltyn_003_v2": "Foltyn 003 v2 — braquage montre en or (version plein écran)",
    "foltyn_004": "ROBBERY GONE WRONG?! HE PULLED A GUN",
    "foltyn_005": "WHY DOES SHE HAVE A GUN?",
    "foltyn_006": "WAIT FOR IT… A $1,000,000 CAR?",
    "foltyn_007": "JUST KIDDING?! HE ROBS THE PAWN SHOP",
    "foltyn_008": "HOW MUCH DID THIS RESTAURANT PAY?",
    "robrun_tuto_002": "Comment débloquer la Lambo (supercar) en 1 run dans ROB RUN",
    "robrun_user_001": "ROB RUN : je sors du parking et on me tire dessus",
    "robrun_004": "ROB RUN astuce : la notoriété à Looty Bay",
}

PLAN_2027 = {
    "titre": "Plan 2027 — GO3D",
    "resume": (
        "Croissance organique gratuite : lives réguliers, clips quotidiens, "
        "tutoriels, campagnes de clipping et offres de montage."
    ),
    "piliers": [
        {
            "titre": "Lives 3–4 soirs par semaine",
            "detail": (
                "Streamer 3 à 4 soirs par semaine, en multistream TikTok, Twitch et Kick "
                "avec un outil gratuit comme Restream."
            ),
        },
        {
            "titre": "Clips et tutoriel chaque semaine",
            "detail": (
                "Publier 3 à 5 clips par live, plus 1 tutoriel de plus d'une minute chaque semaine."
            ),
        },
        {
            "titre": "Campagnes de clipping quotidiennes",
            "detail": (
                "Poster chaque jour des clips de campagnes Content Rewards sur un 2e compte, "
                "pour séparer la croissance du compte principal et les soumissions de campagne."
            ),
        },
        {
            "titre": "Guide Whop pendant les lives",
            "detail": "Présenter et promouvoir le guide Whop pendant les lives.",
        },
        {
            "titre": "GTA VI en principal, ROB RUN en niche",
            "detail": (
                "Garder GTA VI comme contenu principal et ROB RUN comme niche tutoriels / astuces."
            ),
        },
        {
            "titre": "Offres Fiverr de montage vidéo",
            "detail": (
                "Proposer des offres Fiverr de montage (clips, sous-titres, formats 9:16) "
                "en parallèle de la chaîne."
            ),
        },
    ],
}


def now_bkk():
    return datetime.now(TZ)


def time_left():
    if DEADLINE is None:
        return JOB_BUDGET_SEC
    return DEADLINE - time.time()


def budget_ok(needed=8):
    return time_left() > needed


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def dump_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1, allow_nan=False)
        f.write("\n")
    os.replace(tmp, path)


def num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v) if float(v).is_integer() else float(v)
    if isinstance(v, str):
        s = v.strip().replace(",", "").replace(" ", "")
        if not s:
            return None
        try:
            n = float(s)
            return int(n) if n.is_integer() else n
        except ValueError:
            return None
    return None


def parse_compact(s):
    if s is None:
        return None
    s = str(s).replace(",", "").replace("\xa0", "").strip()
    if not s:
        return None
    if re.match(r"^no\s+", s, re.I) or s.lower() in {"no views", "aucune vue"}:
        return 0
    mult = 1
    last = s[-1:].upper()
    if last == "K":
        mult, s = 1000, s[:-1]
    elif last == "M":
        mult, s = 1_000_000, s[:-1]
    try:
        return int(float(s) * mult)
    except Exception:
        return None


def fetch(url, timeout=FETCH_TIMEOUT):
    if not budget_ok(4):
        return ""
    timeout = max(4, min(timeout, int(time_left()) - 1))
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept-Language": "en-US,en;q=0.9",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
            return raw.decode(charset, errors="replace")
    except Exception:
        return ""


def run(cmd, timeout=120):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except Exception as exc:
        return 1, "", str(exc)


def ytdlp_json(url, flat=False):
    if not YTDLP or not budget_ok(YTDLP_TIMEOUT):
        return None
    cmd = [YTDLP, "-J", "--skip-download", "--no-warnings"]
    if flat:
        cmd.append("--flat-playlist")
    cmd.append(url)
    code, out, _err = run(cmd, timeout=min(YTDLP_TIMEOUT, max(8, int(time_left()) - 1)))
    if code != 0 or not out.strip():
        return None
    try:
        return json.loads(out)
    except Exception:
        return None


def rewrite_tiktok_url(url):
    if not url:
        return url
    url = url.replace("https://tiktok.com", "https://www.tiktok.com")
    for old in TT_OLD_USERS:
        url = url.replace(f"/@{old}/", f"/@{TT_USER}/")
        url = url.replace(f"/@{old}", f"/@{TT_USER}")
    return url


def tiktok_id(url):
    m = re.search(r"/video/(\d+)", url or "")
    return m.group(1) if m else None


def youtube_id(url):
    m = re.search(r"(?:v=|shorts/|youtu\.be/)([\w-]{11})", url or "")
    return m.group(1) if m else None


def youtube_shorts_url(url):
    vid = youtube_id(url)
    return f"https://www.youtube.com/shorts/{vid}" if vid else url


def parse_universal(html):
    m = re.search(
        r'<script id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
        html or "",
        re.S,
    )
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def tiktok_profile():
    followers = hearts = videos = None
    nickname = None
    html = fetch(f"https://www.tiktok.com/@{TT_USER}")
    data = parse_universal(html) or {}
    user = (
        ((data.get("__DEFAULT_SCOPE__") or {}).get("webapp.user-detail") or {})
        .get("userInfo")
        or {}
    )
    stats = user.get("stats") or user.get("statsV2") or {}
    info = user.get("user") or {}
    followers = num(stats.get("followerCount"))
    hearts = num(stats.get("heartCount") or stats.get("heart"))
    videos = num(stats.get("videoCount"))
    nickname = info.get("nickname") or None
    if followers is None:
        m = re.findall(r'"followerCount":\s*"?(\d+)', html)
        if m:
            followers = int(m[0])
        likes = re.findall(r'"heartCount":\s*"?(\d+)', html)
        vids = re.findall(r'"videoCount":\s*"?(\d+)', html)
        hearts = int(likes[0]) if likes else hearts
        videos = int(vids[0]) if vids else videos
        nicks = re.findall(r'"nickname":"([^"]+)"', html)
        nickname = nicks[0] if nicks else nickname
    listing = {}
    d = ytdlp_json(f"https://www.tiktok.com/@{TT_USER}", flat=True)
    if d:
        if followers is None:
            followers = num(d.get("channel_follower_count"))
        for e in d.get("entries") or []:
            vid = str(e.get("id") or "")
            if not vid:
                continue
            listing[vid] = {
                "id": vid,
                "url": rewrite_tiktok_url(
                    e.get("url")
                    or e.get("webpage_url")
                    or f"https://www.tiktok.com/@{TT_USER}/video/{vid}"
                ),
                "titre": e.get("title") or e.get("description"),
                "vues": num(e.get("view_count")),
                "likes": num(e.get("like_count")),
                "comm": num(e.get("comment_count")),
                "partages": num(e.get("repost_count")),
                "statut": "ok",
            }
    return {
        "abonnes": followers,
        "jaime": hearts,
        "videos_compte": videos if videos is not None else (len(listing) or None),
        "display": nickname or TT_DISPLAY,
        "listing": listing,
    }


def tiktok_video(url, listing_entry=None):
    url = rewrite_tiktok_url(url)
    vid = tiktok_id(url)
    html = fetch(url) if url else ""
    data = parse_universal(html) or {}
    detail = (data.get("__DEFAULT_SCOPE__") or {}).get("webapp.video-detail") or {}
    status_code = detail.get("statusCode")
    status_msg = (detail.get("statusMsg") or "").strip()
    if status_msg == "status_deleted" or status_code in (10204, 10241) and status_msg == "status_deleted":
        return {
            "vues": None,
            "likes": None,
            "comm": None,
            "partages": None,
            "statut": "supprimé",
            "status_code": status_code,
            "status_msg": status_msg or "status_deleted",
            "titre": None,
            "url": url,
        }
    if status_msg == "status_deleted" or (
        isinstance(status_code, int) and status_code != 0 and "delet" in status_msg.lower()
    ):
        return {
            "vues": None,
            "likes": None,
            "comm": None,
            "partages": None,
            "statut": "supprimé",
            "status_code": status_code,
            "status_msg": status_msg,
            "titre": None,
            "url": url,
        }
    item = ((detail.get("itemInfo") or {}).get("itemStruct") or {})
    stats = item.get("stats") or {}
    stats_v2 = item.get("statsV2") or {}
    if item and (status_code in (0, None) or stats or stats_v2):
        vues = num(stats.get("playCount") if stats.get("playCount") is not None else stats_v2.get("playCount"))
        likes = num(stats.get("diggCount") if stats.get("diggCount") is not None else stats_v2.get("diggCount"))
        comm = num(stats.get("commentCount") if stats.get("commentCount") is not None else stats_v2.get("commentCount"))
        partages = num(stats.get("shareCount") if stats.get("shareCount") is not None else stats_v2.get("shareCount"))
        titre = item.get("desc")
        statut = "0 vue" if vues == 0 else "ok"
        return {
            "vues": vues,
            "likes": likes,
            "comm": comm,
            "partages": partages,
            "statut": statut,
            "status_code": status_code or 0,
            "status_msg": status_msg,
            "titre": titre,
            "url": url,
        }
    if listing_entry and listing_entry.get("vues") is not None:
        vues = listing_entry.get("vues")
        return {
            "vues": vues,
            "likes": listing_entry.get("likes"),
            "comm": listing_entry.get("comm"),
            "partages": listing_entry.get("partages"),
            "statut": "0 vue" if vues == 0 else "ok",
            "status_code": 0,
            "status_msg": "",
            "titre": listing_entry.get("titre"),
            "url": listing_entry.get("url") or url,
        }
    d = ytdlp_json(url) if url else None
    if d and d.get("view_count") is not None:
        vues = num(d.get("view_count"))
        return {
            "vues": vues,
            "likes": num(d.get("like_count")),
            "comm": num(d.get("comment_count")),
            "partages": num(d.get("repost_count")),
            "statut": "0 vue" if vues == 0 else "ok",
            "status_code": 0,
            "status_msg": "",
            "titre": d.get("title") or d.get("description"),
            "url": url,
        }
    if status_code in (10204, 10241) or status_msg in {"status_deleted", "item doesn't exist"}:
        # 10204 without a readable item: treat explicit deleted/not-exist as deleted
        # only when the page itself says deleted; otherwise leave unread.
        if status_msg == "status_deleted" or status_code == 10241:
            return {
                "vues": None,
                "likes": None,
                "comm": None,
                "partages": None,
                "statut": "supprimé",
                "status_code": status_code,
                "status_msg": status_msg,
                "titre": None,
                "url": url,
            }
    return {
        "vues": None,
        "likes": None,
        "comm": None,
        "partages": None,
        "statut": "illisible",
        "status_code": status_code,
        "status_msg": status_msg,
        "titre": None,
        "url": url,
    }


def parse_exact_or_compact(acc, simple):
    if acc:
        if re.match(r"^no\s+", acc.strip(), re.I):
            return 0
        m = re.match(r"^([\d,]+)\s+(?:views?|likes?)$", acc.strip(), re.I)
        if m:
            return int(m.group(1).replace(",", ""))
        n = parse_compact(acc.split()[0] if acc.split() else acc)
        if n is not None:
            return n
    return parse_compact(simple) if simple else None


def youtube_video(url):
    url = youtube_shorts_url(url)
    res = {
        "vues": None,
        "likes": None,
        "comm": None,
        "partages": None,
        "statut": "illisible",
        "titre": None,
        "url": url,
    }
    html = fetch(url)
    if html:
        mv = re.search(
            r'"viewCountFactoidRenderer":\{.*?"factoidRenderer":\{"value":\{"simpleText":"([^"]+)"\},"label":\{"simpleText":"Views"\},"accessibilityText":"([^"]+)"',
            html,
        )
        if mv:
            res["vues"] = parse_exact_or_compact(mv.group(2), mv.group(1))
        if res["vues"] is None:
            m = re.findall(r'"viewCount":"(\d+)"', html)
            if m:
                res["vues"] = int(m[0])
        ml = re.search(
            r'"factoidRenderer":\{"value":\{"simpleText":"([^"]+)"\},"label":\{"simpleText":"Likes"\},"accessibilityText":"([^"]+)"',
            html,
        )
        if ml:
            res["likes"] = parse_exact_or_compact(ml.group(2), ml.group(1))
        if res["likes"] is None:
            m = re.findall(r'"likeCount":"?(\d+)"?', html)
            if m:
                res["likes"] = int(m[0])
        titles = re.findall(r'"overlayMetadataRenderer":\{"primaryText":\{"content":"([^"]+)"', html)
        if not titles:
            titles = re.findall(r'<meta name="title" content="([^"]+)"', html)
        if titles:
            res["titre"] = titles[0]
        if "Video unavailable" in html and res["vues"] is None:
            res["statut"] = "supprimé"
            return res
    if res["vues"] is None or res["likes"] is None:
        d = ytdlp_json(url) or {}
        if res["vues"] is None:
            res["vues"] = num(d.get("view_count"))
        if res["likes"] is None:
            res["likes"] = num(d.get("like_count"))
        if res["comm"] is None:
            res["comm"] = num(d.get("comment_count"))
        if not res["titre"]:
            res["titre"] = d.get("title")
    if res["vues"] is not None:
        res["statut"] = "0 vue" if res["vues"] == 0 else "ok"
    return res


def youtube_channel():
    html = fetch(f"https://www.youtube.com/@{YT_HANDLE}/shorts") or fetch(
        f"https://www.youtube.com/@{YT_HANDLE}"
    )
    ids = list(dict.fromkeys(re.findall(r'"entityId":"shorts-shelf-item-([\w-]{11})"', html)))
    if not ids:
        ids = list(dict.fromkeys(re.findall(r'"videoId":"([\w-]{11})"', html)))
    subs = None
    views_channel = None
    m = re.findall(r'"subscriberCountText":"([^"]+)"', html)
    if m:
        subs = parse_compact(m[0].split()[0])
    if subs is None:
        m = re.findall(r'"accessibilityLabel":"([\d.,]+[KM]?) subscribers?', html)
        if m:
            subs = parse_compact(m[0])
    if subs is None:
        m = re.findall(r"([\d.,]+[KM]?) subscribers?", html)
        if m:
            subs = parse_compact(m[0])
    mv = re.findall(r'"viewCountText":"([^"]+)"', html)
    if mv:
        views_channel = parse_compact(mv[0].split()[0])
    listing = {}
    if not ids:
        d = ytdlp_json(f"https://www.youtube.com/@{YT_HANDLE}/shorts", flat=True) or ytdlp_json(
            f"https://www.youtube.com/@{YT_HANDLE}", flat=True
        )
        if d:
            if subs is None:
                subs = num(d.get("channel_follower_count"))
            for e in d.get("entries") or []:
                vid = e.get("id")
                if vid:
                    ids.append(vid)
                    listing[vid] = e
    # Channel viewCountText is public and exact enough for the dashboard.
    about = fetch(f"https://www.youtube.com/@{YT_HANDLE}/about")
    if about:
        if subs is None:
            m = re.findall(r'"subscriberCountText":"([^"]+)"', about)
            if m:
                subs = parse_compact(m[0].split()[0])
        if views_channel is None:
            mv = re.findall(r'"viewCountText":"([^"]+)"', about)
            if mv:
                views_channel = parse_compact(mv[0].split()[0])
        if subs is None:
            m = re.findall(r'"accessibilityLabel":"([\d.,]+[KM]?) subscribers?', about)
            if m:
                subs = parse_compact(m[0])
    return {
        "ids": ids,
        "abonnes": subs,
        "vues_chaine": views_channel,
        "listing": listing,
    }


def campagne_label(raw):
    if not raw:
        return None
    s = str(raw).strip()
    if not s or s.lower().startswith("aucune"):
        return None
    return s


def statut_campagne(camp, clip, plat, campagne):
    v = camp.get(f"{clip}|{plat}")
    if isinstance(v, dict):
        v = v.get("statut")
    if isinstance(v, str) and v.strip():
        return {
            "soumis": "Soumis · en attente",
            "approuve": "Approuvé",
            "approuvé": "Approuvé",
            "refuse": "Refusé",
            "refusé": "Refusé",
            "programmé": "Programmé",
            "programme": "Programmé",
        }.get(v.strip().lower(), v.strip())
    if campagne:
        return "Publié · soumission non confirmée"
    return "Hors campagne"


def gain_usd(campagne, vues, statut):
    if statut == "supprimé" or not campagne or vues is None:
        return 0.0
    if vues < SEUIL_VUES:
        return 0.0
    return round(vues / 1000 * TAUX * (1 - FRAIS), 2)


def engagement(v, l, c, s):
    if not v or v <= 0:
        return None
    parts = [x for x in (l, c, s) if x is not None]
    if not parts:
        return None
    return round(sum(parts) / v * 100, 2)


def ssum(vals):
    vals = [v for v in vals if isinstance(v, (int, float))]
    return sum(vals) if vals else None


def titre_for(clip, source, scraped):
    return (
        TITRES.get(clip)
        or (source or {}).get("sujet")
        or (source or {}).get("hook")
        or (source or {}).get("youtube_titre")
        or scraped
        or clip
    )


def tt_date(url):
    try:
        vid = int(tiktok_id(url))
        return datetime.fromtimestamp(vid >> 32, TZ).isoformat()
    except Exception:
        return None


def collect_posts(sources):
    posts = []
    seen = set()
    seen_urls = set()

    def add(clip, plat, url, campagne, source):
        url = rewrite_tiktok_url(url) if plat == "TikTok" else url
        key = (clip, plat, url)
        url_key = (plat, tiktok_id(url) or youtube_id(url) or url)
        if not url or key in seen or url_key in seen_urls:
            return
        seen.add(key)
        seen_urls.add(url_key)
        posts.append(
            {
                "clip": clip,
                "plateforme": plat,
                "url": url,
                "campagne": campagne_label(campagne),
                "source": source,
            }
        )

    source_by_clip = {c.get("clip"): c for c in sources if c.get("clip")}
    for known in KNOWN_POSTS:
        add(
            known["clip"],
            known["plateforme"],
            known["url"],
            known.get("campagne"),
            source_by_clip.get(known["clip"]) or known,
        )

    for c in sources:
        clip = c.get("clip")
        if not clip or str(clip).startswith("_"):
            continue
        urls = dict(c.get("urls") or {})
        if c.get("url_tiktok"):
            urls["tiktok"] = c["url_tiktok"]
        if c.get("url_youtube"):
            urls["youtube"] = c["url_youtube"]
        campagne = c.get("campagne")
        if urls.get("tiktok") or c.get("publie_tiktok"):
            add(clip, "TikTok", urls.get("tiktok"), campagne, c)
        if c.get("v2_tiktok_url"):
            add(f"{clip}_v2" if not str(clip).endswith("_v2") else clip, "TikTok", c["v2_tiktok_url"], None, c)
        if urls.get("youtube") or c.get("publie_youtube"):
            add(clip, "YouTube", urls.get("youtube"), campagne, c)
        if urls.get("x"):
            add(clip, "X", urls.get("x"), None, c)
    return posts


def scheduled_rows(sources, published_keys):
    rows = []
    for c in sources:
        clip = c.get("clip")
        if not clip or str(clip).startswith("_"):
            continue
        campagne = campagne_label(c.get("campagne"))
        if (clip, "TikTok") not in published_keys and (c.get("tiktok_scheduled") or c.get("tiktok_programme") or c.get("tiktok_slot_prevu")):
            rows.append(
                {
                    "clip": clip,
                    "titre": titre_for(clip, c, None),
                    "plateforme": "TikTok",
                    "url": None,
                    "campagne": campagne,
                    "vues": None,
                    "likes": None,
                    "statut": "programmé",
                    "statut_campagne": "À soumettre après publication" if campagne else "Hors campagne",
                    "date": c.get("tiktok_scheduled") or c.get("tiktok_programme") or c.get("tiktok_slot_prevu"),
                    "gain_estime_usd": 0.0,
                }
            )
        if (clip, "YouTube") not in published_keys and c.get("youtube_scheduled"):
            rows.append(
                {
                    "clip": clip,
                    "titre": titre_for(clip, c, c.get("youtube_titre")),
                    "plateforme": "YouTube",
                    "url": None,
                    "campagne": campagne,
                    "vues": None,
                    "likes": None,
                    "statut": "programmé",
                    "statut_campagne": "À soumettre après publication" if campagne else "Hors campagne",
                    "date": c.get("youtube_scheduled"),
                    "gain_estime_usd": 0.0,
                }
            )
    return rows


def parse_ts(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=TZ)
        return d.astimezone(TZ)
    except Exception:
        return None


def series_from_history(hist, getter):
    pts = []
    for snap in hist:
        ts = parse_ts(snap.get("ts"))
        val = getter(snap)
        if ts is None or not isinstance(val, (int, float)):
            continue
        pts.append((ts, float(val)))
    pts.sort(key=lambda x: x[0])
    return pts


def growth_per_day(pts, min_hours=6):
    if len(pts) < 2:
        return None
    t0, v0 = pts[0]
    t1, v1 = pts[-1]
    hours = (t1 - t0).total_seconds() / 3600
    if hours < min_hours:
        # Fall back to the last two distinct points if the full span is short.
        t0, v0 = pts[-2]
        t1, v1 = pts[-1]
        hours = (t1 - t0).total_seconds() / 3600
        if hours <= 0:
            return None
    days = hours / 24
    if days <= 0:
        return None
    return (v1 - v0) / days


def post_identity(post):
    url = post.get("url") or ""
    plat = post.get("plateforme")
    if plat == "TikTok":
        vid = tiktok_id(url)
        return ("TikTok", vid) if vid else None
    if plat == "YouTube":
        vid = youtube_id(url)
        return ("YouTube", vid) if vid else None
    return (plat, url) if url else None


def snapshot_view_map(snap, plateforme=None):
    out = {}
    for p in snap.get("posts") or []:
        if plateforme and p.get("plateforme") != plateforme:
            continue
        if p.get("statut") == "supprimé":
            continue
        ident = post_identity(p)
        if not ident or not isinstance(p.get("vues"), (int, float)):
            continue
        out[ident] = float(p["vues"])
    return out


def chained_views_per_day(hist, plateforme=None):
    """Growth from consecutive snapshots, counting only videos present in both.

    Newly discovered videos are ignored so a larger catalogue is not treated as growth.
    """
    total_delta = 0.0
    total_days = 0.0
    first_ts = last_ts = None
    first_sum = last_sum = None
    pairs = 0
    for prev, cur in zip(hist, hist[1:]):
        t0, t1 = parse_ts(prev.get("ts")), parse_ts(cur.get("ts"))
        if not t0 or not t1:
            continue
        days = (t1 - t0).total_seconds() / 86400
        if days <= 0:
            continue
        a, b = snapshot_view_map(prev, plateforme), snapshot_view_map(cur, plateforme)
        overlap = set(a) & set(b)
        if not overlap:
            continue
        delta = sum(b[i] - a[i] for i in overlap)
        total_delta += delta
        total_days += days
        pairs += 1
        if first_ts is None:
            first_ts, first_sum = t0, sum(a[i] for i in overlap)
        last_ts, last_sum = t1, sum(b[i] for i in overlap)
    if pairs == 0 or total_days <= 0:
        return None, None
    meta = {
        "delta": total_delta,
        "jours": total_days,
        "paires": pairs,
        "debut": first_ts,
        "fin": last_ts,
        "vues_debut": first_sum,
        "vues_fin": last_sum,
    }
    return total_delta / total_days, meta


def last_numeric(pts):
    return pts[-1][1] if pts else None


def video_views_series(hist, clip, plat):
    pts = []
    for snap in hist:
        ts = parse_ts(snap.get("ts"))
        if ts is None:
            continue
        for p in snap.get("posts") or []:
            if p.get("clip") == clip and p.get("plateforme") == plat and isinstance(p.get("vues"), (int, float)):
                pts.append((ts, float(p["vues"])))
                break
    pts.sort(key=lambda x: x[0])
    return pts


def fmt_rate(v, digits=2):
    if v is None:
        return None
    return round(v, digits)


def fr_num(v, digits=None):
    if v is None:
        return "—"
    if digits is None:
        if isinstance(v, float) and not float(v).is_integer():
            s = f"{v:.3f}".rstrip("0").rstrip(".")
        else:
            s = str(int(v) if isinstance(v, float) else v)
    else:
        s = f"{float(v):.{digits}f}"
    return s.replace(".", ",")


def build_previsions(hist, stats, videos, now):
    foll_pts = series_from_history(hist, lambda s: (s.get("abonnes") or {}).get("tiktok"))
    foll_day = growth_per_day(foll_pts)
    vues_day, vues_meta = chained_views_per_day(hist)
    vues_tt_day, vues_tt_meta = chained_views_per_day(hist, "TikTok")
    vues_yt_day, vues_yt_meta = chained_views_per_day(hist, "YouTube")

    current_foll = stats["tiktok"]["abonnes"]
    if current_foll is None:
        current_foll = last_numeric(foll_pts)
        if current_foll is not None:
            current_foll = int(current_foll)

    live = {
        "objectif": LIVE_GOAL,
        "abonnes_actuels": current_foll,
        "restants": None if current_foll is None else max(LIVE_GOAL - int(current_foll), 0),
        "abonnes_par_jour": fmt_rate(foll_day, 3),
        "date_estimee": None,
        "jours_estimes": None,
        "atteint": bool(current_foll is not None and current_foll >= LIVE_GOAL),
        "explication": "",
    }
    if live["atteint"]:
        live["date_estimee"] = now.strftime("%d/%m/%Y")
        live["jours_estimes"] = 0
        live["explication"] = (
            f"Objectif LIVE déjà atteint : {current_foll} abonnés TikTok ≥ {LIVE_GOAL}."
        )
    elif current_foll is None:
        live["explication"] = (
            "Impossible d'estimer la date LIVE : le nombre d'abonnés TikTok n'est pas lisible."
        )
    elif foll_day is None:
        live["explication"] = (
            "Pas assez de relevés d'abonnés TikTok dans stats_history.json pour calculer un rythme réel."
        )
    elif foll_day <= 0:
        live["explication"] = (
            f"Le rythme mesuré est de {fr_num(foll_day, 3)} abonné/jour "
            f"({int(foll_pts[0][1])} → {int(foll_pts[-1][1])} entre "
            f"{foll_pts[0][0].strftime('%d/%m/%Y %H:%M')} et {foll_pts[-1][0].strftime('%d/%m/%Y %H:%M')}). "
            "Sans croissance positive, aucune date LIVE n'est projetée."
        )
    else:
        jours = live["restants"] / foll_day
        eta = now + timedelta(days=jours)
        live["jours_estimes"] = round(jours, 1)
        live["date_estimee"] = eta.strftime("%d/%m/%Y")
        span_days = (foll_pts[-1][0] - foll_pts[0][0]).total_seconds() / 86400
        live["explication"] = (
            f"Rythme réel : ({int(foll_pts[-1][1])} − {int(foll_pts[0][1])}) abonnés / "
            f"{fr_num(span_days, 2)} jours "
            f"= {fr_num(foll_day, 3)} abonné/jour. "
            f"Il reste {live['restants']} abonnés pour atteindre {LIVE_GOAL}, "
            f"soit {fr_num(live['jours_estimes'], 1)} jours à ce rythme, vers le {live['date_estimee']}."
        )

    # Per campaign video: days to 20k using that video's own history.
    camp_videos = [
        v
        for v in videos
        if v.get("campagne") and v.get("statut") not in {"supprimé", "programmé"} and v.get("plateforme") in {"TikTok", "YouTube"}
    ]
    projections_videos = []
    for v in camp_videos:
        pts = video_views_series(hist, v["clip"], v["plateforme"])
        rate = growth_per_day(pts, min_hours=3)
        current = v.get("vues")
        item = {
            "clip": v["clip"],
            "plateforme": v["plateforme"],
            "campagne": v["campagne"],
            "vues": current,
            "vues_par_jour": fmt_rate(rate, 2),
            "jours_vers_seuil": None,
            "date_seuil": None,
            "gain_actuel_usd": v.get("gain_estime_usd") or 0.0,
            "gain_projete_30j_usd": 0.0,
        }
        if isinstance(current, (int, float)) and current >= SEUIL_VUES:
            item["jours_vers_seuil"] = 0
            item["date_seuil"] = now.strftime("%d/%m/%Y")
            daily_gain = ((rate or 0) / 1000) * TAUX * (1 - FRAIS) if rate and rate > 0 else 0
            item["gain_projete_30j_usd"] = round((current + max(rate or 0, 0) * 30) / 1000 * TAUX * (1 - FRAIS), 2)
            item["gain_quotidien_apres_seuil_usd"] = round(daily_gain, 4)
        elif isinstance(current, (int, float)) and rate and rate > 0:
            jours = (SEUIL_VUES - current) / rate
            item["jours_vers_seuil"] = round(jours, 1)
            item["date_seuil"] = (now + timedelta(days=jours)).strftime("%d/%m/%Y")
            projected_30 = current + rate * 30
            if projected_30 >= SEUIL_VUES:
                item["gain_projete_30j_usd"] = round(projected_30 / 1000 * TAUX * (1 - FRAIS), 2)
        projections_videos.append(item)

    current_gain = round(sum(v.get("gain_estime_usd") or 0 for v in videos), 2)
    proj_30 = round(sum(x["gain_projete_30j_usd"] for x in projections_videos), 2)
    best = None
    dated = [x for x in projections_videos if x.get("jours_vers_seuil") is not None]
    if dated:
        best = sorted(dated, key=lambda x: (x["jours_vers_seuil"], -(x["vues"] or 0)))[0]

    if vues_meta:
        vues_expl = (
            f"Rythme mesuré uniquement sur les vidéos présentes dans deux relevés consécutifs "
            f"({vues_meta['paires']} paires, {fr_num(vues_meta['jours'], 2)} jours cumulés) : "
            f"delta réel {fr_num(vues_meta['delta'], 0)} vues, soit {fr_num(vues_day, 1)} vues/jour. "
            "Les vidéos nouvellement découvertes ne sont pas comptées comme de la croissance."
        )
    else:
        vues_expl = "Pas assez de relevés comparables dans stats_history.json pour calculer les vues/jour."

    if best:
        camp_expl = (
            f"Seuil Content Rewards : {SEUIL_VUES} vues (paiement minimum {fr_num(SEUIL_MIN_USD, 0)} $ "
            f"à {fr_num(TAUX, 2)} $/1 000 vues). Gain = vues/1000 × {fr_num(TAUX, 2)} × (1 − {fr_num(FRAIS, 2)}). "
            f"Vidéo campagne la plus proche du seuil : {best['clip']} ({best['plateforme']}) "
            f"avec {best['vues']} vues"
        ).replace(",", " ")
        if best["vues_par_jour"] is not None:
            camp_expl += f" et {fr_num(best['vues_par_jour'], 2)} vues/jour mesurées"
        if best["jours_vers_seuil"] == 0:
            camp_expl += ". Seuil déjà atteint."
        elif best["date_seuil"]:
            camp_expl += f". À ce rythme, seuil vers le {best['date_seuil']} ({fr_num(best['jours_vers_seuil'], 1)} jours)."
        else:
            camp_expl += ". Rythme insuffisant pour projeter le seuil."
    else:
        camp_expl = (
            f"Aucun clip de campagne n'a assez d'historique de vues pour projeter le seuil de {SEUIL_VUES} vues. "
            f"Gain actuel calculé uniquement sur les vidéos ≥ {SEUIL_VUES} vues : ${current_gain:.2f}."
        )

    return {
        "calcule_le": now.isoformat(timespec="seconds"),
        "source": "stats_history.json (rythmes réels, aucun chiffre inventé)",
        "abonnes_tiktok_par_jour": fmt_rate(foll_day, 3),
        "vues_par_jour": fmt_rate(vues_day, 1),
        "vues_tiktok_par_jour": fmt_rate(vues_tt_day, 1),
        "vues_youtube_par_jour": fmt_rate(vues_yt_day, 1),
        "live": live,
        "gains": {
            "actuel_usd": current_gain,
            "projete_30j_usd": proj_30,
            "seuil_vues": SEUIL_VUES,
            "taux_usd_par_1000": TAUX,
            "frais_pct": int(FRAIS * 100),
            "meilleure_video": best,
            "videos": projections_videos,
            "explication": camp_expl,
        },
        "explications": {
            "abonnes": live["explication"],
            "vues": vues_expl,
            "gains": camp_expl,
            "methode": (
                "Chaque rythme = (valeur finale − valeur initiale) / durée réelle entre le premier et le dernier "
                "relevé numérique de stats_history.json. Les prévisions s'arrêtent si l'historique est trop court "
                "ou si le rythme n'est pas positif."
            ),
        },
        "historique_points": {
            "abonnes_tiktok": len(foll_pts),
            "vues_paires": (vues_meta or {}).get("paires"),
        },
    }


def video_lookup_key(row):
    plat = row.get("plateforme")
    url = row.get("url") or ""
    if plat == "TikTok":
        vid = tiktok_id(url)
        if vid:
            return ("TikTok", vid)
    if plat == "YouTube":
        vid = youtube_id(url)
        if vid:
            return ("YouTube", vid)
    return (plat, row.get("clip"), url)


def previous_video_map(page):
    out = {}
    for row in (page or {}).get("videos") or []:
        if row.get("statut") == "programmé":
            continue
        key = video_lookup_key(row)
        if key:
            out[key] = row
        clip_key = (row.get("plateforme"), row.get("clip"))
        out.setdefault(clip_key, row)
    return out


def fill_missing(current, previous):
    if current is None and previous is not None:
        return previous, True
    return current, False


def restore_profile(profile, prev_stats, notes):
    prev_tt = (prev_stats or {}).get("tiktok") or {}
    kept = False
    profile["abonnes"], used = fill_missing(profile.get("abonnes"), prev_tt.get("abonnes"))
    kept = kept or used
    profile["jaime"], used = fill_missing(profile.get("jaime"), prev_tt.get("jaime"))
    kept = kept or used
    profile["videos_compte"], used = fill_missing(profile.get("videos_compte"), prev_tt.get("videos"))
    kept = kept or used
    if not profile.get("display") and prev_tt.get("display"):
        profile["display"] = prev_tt.get("display")
    if kept:
        notes.append("TikTok partiellement illisible : dernières valeurs de profil conservées.")
    return profile


def restore_youtube(yt, prev_stats, prev_videos, notes):
    prev_yt = (prev_stats or {}).get("youtube") or {}
    kept = False
    yt["abonnes"], used = fill_missing(yt.get("abonnes"), prev_yt.get("abonnes"))
    kept = kept or used
    yt["vues_chaine"], used = fill_missing(yt.get("vues_chaine"), prev_yt.get("vues_chaine"))
    kept = kept or used
    if not yt.get("ids"):
        ids = []
        listing = dict(yt.get("listing") or {})
        for row in prev_videos or []:
            if row.get("plateforme") != "YouTube" or row.get("statut") == "programmé":
                continue
            vid = youtube_id(row.get("url"))
            if vid and vid not in ids:
                ids.append(vid)
                listing.setdefault(vid, {"id": vid, "title": row.get("titre")})
        if ids:
            yt["ids"] = ids
            yt["listing"] = listing
            kept = True
    if kept:
        notes.append("YouTube partiellement illisible : dernières valeurs de chaîne conservées.")
    return yt


def restore_listing(profile, prev_videos, notes):
    listing = dict(profile.get("listing") or {})
    if listing:
        return profile
    restored = 0
    for row in prev_videos or []:
        if row.get("plateforme") != "TikTok" or row.get("statut") == "programmé":
            continue
        vid = tiktok_id(row.get("url"))
        if not vid or vid in listing:
            continue
        listing[vid] = {
            "id": vid,
            "url": row.get("url"),
            "titre": row.get("titre"),
            "vues": row.get("vues"),
            "likes": row.get("likes"),
            "comm": row.get("comm"),
            "partages": row.get("partages"),
            "statut": row.get("statut") or "ok",
        }
        restored += 1
    if restored:
        profile["listing"] = listing
        notes.append("Liste TikTok indisponible : vidéos déjà connues conservées.")
    return profile


def restore_video_stats(st, prev_row):
    if not prev_row:
        return st, False
    statut = st.get("statut") or "illisible"
    if statut == "supprimé":
        return st, False
    if prev_row.get("statut") == "supprimé" and statut == "illisible":
        restored = dict(st)
        restored["statut"] = "supprimé"
        restored["vues"] = None
        restored["likes"] = None
        restored["comm"] = None
        restored["partages"] = None
        restored["titre"] = restored.get("titre") or prev_row.get("titre")
        return restored, True
    unread = statut == "illisible" or (
        st.get("vues") is None and statut not in {"0 vue", "statique", "programmé"}
    )
    if not unread:
        if not st.get("titre") and prev_row.get("titre"):
            st = dict(st)
            st["titre"] = prev_row.get("titre")
        return st, False
    restored = dict(st)
    restored["vues"] = prev_row.get("vues")
    restored["likes"] = prev_row.get("likes")
    restored["comm"] = prev_row.get("comm")
    restored["partages"] = prev_row.get("partages")
    restored["titre"] = restored.get("titre") or prev_row.get("titre")
    restored["url"] = restored.get("url") or prev_row.get("url")
    prev_statut = prev_row.get("statut")
    if prev_statut in {"ok", "0 vue", "statique", "supprimé"}:
        restored["statut"] = prev_statut
    elif restored.get("vues") == 0:
        restored["statut"] = "0 vue"
    elif restored.get("vues") is not None:
        restored["statut"] = "ok"
    return restored, True


def comparable_payload(page):
    videos = []
    for row in (page or {}).get("videos") or []:
        videos.append(
            {
                "clip": row.get("clip"),
                "plateforme": row.get("plateforme"),
                "url": row.get("url"),
                "campagne": row.get("campagne"),
                "vues": row.get("vues"),
                "likes": row.get("likes"),
                "comm": row.get("comm"),
                "partages": row.get("partages"),
                "statut": row.get("statut"),
                "statut_campagne": row.get("statut_campagne"),
                "gain_estime_usd": row.get("gain_estime_usd"),
            }
        )
    stats = dict((page or {}).get("stats") or {})
    stats.pop("notes", None)
    return {"stats": stats, "videos": videos}


def rewrite_sources_handles(sources):
    changed = False
    text = json.dumps(sources, ensure_ascii=False)
    new = text
    for old in TT_OLD_USERS:
        new = new.replace(f"@{old}", f"@{TT_USER}")
    if new != text:
        sources = json.loads(new)
        changed = True
    return sources, changed


def main():
    global DEADLINE
    DEADLINE = time.time() + JOB_BUDGET_SEC
    now = now_bkk()
    notes = []
    sources = load_json(SOURCES, [])
    if not isinstance(sources, list):
        sources = []
    sources, src_changed = rewrite_sources_handles(sources)
    camp = load_json(CAMPAGNES, {})
    if not isinstance(camp, dict):
        camp = {}
    hist = load_json(HISTORY, [])
    if not isinstance(hist, list):
        hist = []
    previous = load_json(OUT, {})
    if not isinstance(previous, dict):
        previous = {}
    prev_stats = previous.get("stats") or {}
    prev_videos = previous.get("videos") or []
    prev_map = previous_video_map(previous)

    profile = tiktok_profile()
    yt = youtube_channel()
    profile = restore_profile(profile, prev_stats, notes)
    profile = restore_listing(profile, prev_videos, notes)
    yt = restore_youtube(yt, prev_stats, prev_videos, notes)
    posts = collect_posts(sources)

    known_tt = {tiktok_id(p["url"]) for p in posts if p["plateforme"] == "TikTok"}
    for vid, entry in profile["listing"].items():
        if vid not in known_tt:
            posts.append(
                {
                    "clip": f"tt_{vid}",
                    "plateforme": "TikTok",
                    "url": entry["url"],
                    "campagne": None,
                    "source": {"clip": f"tt_{vid}", "sujet": entry.get("titre")},
                }
            )
            known_tt.add(vid)

    known_yt = {youtube_id(p["url"]) for p in posts if p["plateforme"] == "YouTube"}
    for vid in yt["ids"]:
        if vid and vid not in known_yt:
            posts.append(
                {
                    "clip": f"yt_{vid}",
                    "plateforme": "YouTube",
                    "url": f"https://www.youtube.com/shorts/{vid}",
                    "campagne": None,
                    "source": {"clip": f"yt_{vid}"},
                }
            )
            known_yt.add(vid)

    seen_prev = {(p["plateforme"], tiktok_id(p["url"]) or youtube_id(p["url"]) or p["url"]) for p in posts}
    for row in prev_videos:
        if row.get("statut") == "programmé" or not row.get("url"):
            continue
        ident = (row.get("plateforme"), tiktok_id(row.get("url")) or youtube_id(row.get("url")) or row.get("url"))
        if ident in seen_prev:
            continue
        posts.append(
            {
                "clip": row.get("clip"),
                "plateforme": row.get("plateforme"),
                "url": row.get("url"),
                "campagne": row.get("campagne"),
                "source": {"clip": row.get("clip"), "sujet": row.get("titre")},
            }
        )
        seen_prev.add(ident)

    rows = []
    kept_videos = 0
    for i, p in enumerate(posts):
        prev_row = prev_map.get(video_lookup_key(p)) or prev_map.get((p["plateforme"], p["clip"]))
        if p["plateforme"] == "TikTok":
            vid = tiktok_id(p["url"])
            if budget_ok(6):
                st = tiktok_video(p["url"], profile["listing"].get(vid) if vid else None)
                time.sleep(0.12)
            else:
                st = {
                    "vues": None,
                    "likes": None,
                    "comm": None,
                    "partages": None,
                    "statut": "illisible",
                    "titre": None,
                    "url": p["url"],
                }
        elif p["plateforme"] == "YouTube":
            if budget_ok(6):
                st = youtube_video(p["url"])
                time.sleep(0.08)
            else:
                st = {
                    "vues": None,
                    "likes": None,
                    "comm": None,
                    "partages": None,
                    "statut": "illisible",
                    "titre": None,
                    "url": p["url"],
                }
        else:
            st = {
                "vues": X_STATIC["vues"] if p["clip"] == "robrun_user_001" else None,
                "likes": None,
                "comm": None,
                "partages": None,
                "statut": "statique",
                "titre": None,
                "url": p["url"],
            }
        st, kept = restore_video_stats(st, prev_row)
        if kept:
            kept_videos += 1
        statut = st.get("statut") or "illisible"
        campagne = p.get("campagne")
        row = {
            "clip": p["clip"],
            "titre": titre_for(p["clip"], p.get("source"), st.get("titre")),
            "plateforme": p["plateforme"],
            "url": st.get("url") or p["url"],
            "campagne": campagne,
            "vues": None if statut == "supprimé" else st.get("vues"),
            "likes": None if statut == "supprimé" else st.get("likes"),
            "comm": None if statut == "supprimé" else st.get("comm"),
            "partages": None if statut == "supprimé" else st.get("partages"),
            "engagement": None
            if statut == "supprimé"
            else engagement(st.get("vues"), st.get("likes"), st.get("comm"), st.get("partages")),
            "statut": statut,
            "statut_campagne": statut_campagne(camp, p["clip"].replace("_v2", " v2") if p["clip"].endswith("_v2") else p["clip"], p["plateforme"], campagne)
            if p["plateforme"] != "X"
            else "Hors campagne",
            "gain_estime_usd": gain_usd(campagne, st.get("vues"), statut),
            "date": tt_date(p["url"]) if p["plateforme"] == "TikTok" else None,
        }
        if statut == "supprimé":
            row["vues_affichees"] = "supprimé"
        elif statut == "0 vue":
            row["vues_affichees"] = "0 vue"
        elif row["vues"] is None:
            row["vues_affichees"] = "illisible"
        else:
            row["vues_affichees"] = row["vues"]
        rows.append(row)
        print(f"[{i+1}/{len(posts)}] {p['plateforme']} {p['clip']}: {row['statut']} vues={row['vues']}", file=sys.stderr)

    published_keys = {(r["clip"].replace("_v2", ""), r["plateforme"]) for r in rows}
    published_keys |= {(r["clip"], r["plateforme"]) for r in rows}
    videos = rows + scheduled_rows(sources, published_keys)

    live_rows = [r for r in rows if r["statut"] != "supprimé"]
    vues_tt = ssum([r["vues"] for r in live_rows if r["plateforme"] == "TikTok"])
    vues_yt = ssum([r["vues"] for r in live_rows if r["plateforme"] == "YouTube"])
    vues_tot = ssum([vues_tt, vues_yt])
    likes_tot = ssum([r["likes"] for r in live_rows if r["plateforme"] in {"TikTok", "YouTube"}])
    inter = ssum(
        [
            (r["likes"] or 0) + (r["comm"] or 0) + (r["partages"] or 0)
            for r in live_rows
            if r["vues"]
        ]
    )
    vues_eng = ssum([r["vues"] for r in live_rows if r["vues"]])
    eng_moy = round(inter / vues_eng * 100, 2) if vues_eng and inter is not None else None

    gains = {}
    for camp_name, label in (("GTA 6 x Foltyn", "foltyn"), ("CAYLUS GTA 6", "caylus")):
        elig = [
            r
            for r in live_rows
            if r.get("campagne") == camp_name and isinstance(r.get("vues"), (int, float)) and r["vues"] >= SEUIL_VUES
        ]
        g = round(sum(r["vues"] for r in elig) / 1000 * TAUX * (1 - FRAIS), 2) if elig else 0.0
        gains[label] = {
            "campagne": camp_name,
            "gain_estime_usd": g,
            "posts_eligibles": len(elig),
            "vues_campagne": ssum([r["vues"] for r in live_rows if r.get("campagne") == camp_name]),
        }
    gains_total = round(sum(v["gain_estime_usd"] for v in gains.values()), 2)

    if kept_videos:
        notes.append(
            f"{kept_videos} vidéo(s) illisible(s) cette fois : dernières valeurs connues conservées."
        )
    if profile["abonnes"] is None:
        notes.append("Abonnés TikTok : non lisibles cette fois.")
    if yt["abonnes"] is None:
        notes.append("Abonnés YouTube : compteur non affiché publiquement.")
    deleted = [r["clip"] + " · " + r["plateforme"] for r in rows if r["statut"] == "supprimé"]
    if deleted:
        notes.append("Vidéos TikTok supprimées : " + ", ".join(deleted) + ".")
    notes.append(X_STATIC["note"])
    notes.append(
        f"Compte TikTok suivi : @{TT_USER} ({profile.get('display') or TT_DISPLAY}). Ancien identifiant @remake4play."
    )

    snap = {
        "ts": now.isoformat(timespec="seconds"),
        "maj": now.strftime("%d/%m/%Y %H:%M") + " (heure de Bangkok)",
        "abonnes": {"tiktok": profile["abonnes"], "youtube": yt["abonnes"], "x": X_STATIC["abonnes"]},
        "tiktok_jaime_total": profile["jaime"],
        "tiktok_videos_compte": profile["videos_compte"],
        "totaux": {"vues": vues_tot, "likes": likes_tot, "engagement_moyen": eng_moy},
        "gains": gains,
        "posts": [
            {
                "clip": r["clip"],
                "plateforme": r["plateforme"],
                "url": r["url"],
                "campagne": r["campagne"],
                "vues": r["vues"],
                "likes": r["likes"],
                "comm": r["comm"],
                "partages": r["partages"],
                "engagement": r["engagement"],
                "statut": r["statut"],
                "statut_campagne": r["statut_campagne"],
            }
            for r in rows
        ],
        "notes": notes,
    }

    hist.append(snap)
    hist = hist[-HISTORY_CAP:]

    stats = {
        "tiktok": {
            "handle": TT_USER,
            "display": profile.get("display") or TT_DISPLAY,
            "url": f"https://www.tiktok.com/@{TT_USER}",
            "abonnes": profile["abonnes"],
            "objectif_live": LIVE_GOAL,
            "progression_live_pct": None
            if profile["abonnes"] is None
            else round(min(profile["abonnes"] / LIVE_GOAL, 1) * 100, 1),
            "vues": vues_tt,
            "jaime": profile["jaime"],
            "videos": profile["videos_compte"],
        },
        "youtube": {
            "handle": YT_HANDLE,
            "url": f"https://www.youtube.com/@{YT_HANDLE}",
            "abonnes": yt["abonnes"],
            "vues": vues_yt if vues_yt is not None else yt.get("vues_chaine"),
            "vues_chaine": yt.get("vues_chaine"),
            "videos": len(yt["ids"]) or None,
        },
        "x": X_STATIC,
        "gains": {
            "total_usd": gains_total,
            "foltyn": gains["foltyn"],
            "caylus": gains["caylus"],
            "regles": {
                "taux_usd_par_1000": TAUX,
                "frais_pct": int(FRAIS * 100),
                "seuil_min_usd": SEUIL_MIN_USD,
                "seuil_vues": SEUIL_VUES,
                "formule": "gain = vues/1000 × 1,50 × 0,90 uniquement si la vidéo atteint 20 000 vues",
            },
        },
        "totaux": snap["totaux"],
        "notes": notes,
    }

    previsions = build_previsions(hist, stats, videos, now)
    page = {
        "maj": snap["maj"],
        "ts": snap["ts"],
        "fuseau": "Asia/Bangkok (UTC+7)",
        "stats": stats,
        "videos": videos,
        "previsions": previsions,
        "plan2027": PLAN_2027,
        "historique": [
            {
                "t": (h.get("maj") or "").replace(" (heure de Bangkok)", ""),
                "ts": h.get("ts"),
                "vues": (h.get("totaux") or {}).get("vues"),
                "abonnes_tiktok": (h.get("abonnes") or {}).get("tiktok"),
                "abonnes_youtube": (h.get("abonnes") or {}).get("youtube"),
            }
            for h in hist
        ],
    }

    if previous and comparable_payload(previous) == comparable_payload(page):
        if src_changed:
            dump_json(SOURCES, sources)
        print(json.dumps({"ok": True, "changed": False, "maj": previous.get("maj"), "videos": len(videos), "vues": vues_tot}, ensure_ascii=False))
        return 0

    dump_json(HISTORY, hist)
    dump_json(OUT, page)
    if src_changed:
        dump_json(SOURCES, sources)
    print(json.dumps({"ok": True, "changed": True, "maj": page["maj"], "videos": len(videos), "vues": vues_tot}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(1)
