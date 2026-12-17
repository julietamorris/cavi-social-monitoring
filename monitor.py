"""Monitor de menciones de Caviahue (Instagram, Facebook, TikTok, X) con Apify.

Reglas:
  1. Se muestra una publicación O un comentario si SU PROPIO texto nombra una keyword.
     Si el caption no dice caviahue pero un comentario sí, el comentario aparece.
  2. Se excluyen los posteos propios (OWN_ACCOUNTS) y los comentarios escritos por tus cuentas.
  3. Se descarta todo texto con palabras de EXCLUDED (turismo del pueblo, hoteles, etc.).
  4. Si un comentario solo dice "caviahue" a secas (ambiguo, puede ser el pueblo) y el post
     donde está es de turismo (tiene palabras excluidas), se descarta. Si nombra la marca
     (cremas caviahue, mineral face, cremascaviahue) se queda siempre.

Uso:
  APIFY_TOKEN=... python monitor.py            recolecta y actualiza results.json
  python monitor.py --refilter                 reaplica las reglas a results.json (sin Apify, gratis)
  python monitor.py --selftest                 prueba las reglas sin conexión

Los actores de Instagram y Facebook son los que ya usabas. Los de TikTok y X y sus campos de entrada
son una propuesta no verificada contra Apify: revisá la primera corrida y ajustá los nombres si hace falta.
"""
import json
import os
import re
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

try:
    from apify_client import ApifyClient
except ImportError:  # permite correr --refilter y --selftest sin la librería
    ApifyClient = None

OUTPUT_FILE = Path(os.environ.get("OUTPUT_FILE", "results.json"))

# ---------------------------------------------------------------- reglas
KEYWORDS = ["caviahue", "cremas caviahue", "mineral face", "cremascaviahue"]
# "agua termal" solo es demasiado genérico (entra cualquier marca). Si lo querés, agregalo arriba.
WEAK_KEYWORDS = {"caviahue"}  # puede referirse al pueblo, no necesariamente a la marca

OWN_ACCOUNTS = {"cremascaviahue"}  # sumá acá otras cuentas propias (sin @)
SCAN_OWN_POST_COMMENTS = False     # True = también leer comentarios de tus posteos (cuesta más)
ONLY_BRAND_TERMS = False           # True = ignorar textos que solo dicen "caviahue" a secas (quita casi todo el ruido del pueblo)

EXCLUDED = [
    "ski", "resort", "hotel", "alojarse", "hospedarse", "alojamiento", "salto del agrio",
    "paisaje", "destino", "turismo", "viaje",
    "cascada de la usina", "cascada", "usina",
]
# Candidatas para sumar si sigue entrando ruido del pueblo (revisalas: pueden aparecer en posts de la marca):
# "nieve", "cabana", "como llegar", "como llego", "alerta", "volcan", "termas", "neuquen", "patagonia"

# ---------------------------------------------------------------- límites de costo
IG_HASHTAGS = ["caviahue", "cremascaviahue", "mineralface"]
IG_POSTS_PER_HASHTAG, IG_MAX_POSTS_FOR_COMMENTS, IG_COMMENTS_PER_POST = 50, 40, 100
TT_HASHTAGS = ["caviahue", "cremascaviahue", "mineralface"]
TT_QUERIES = ["cremas caviahue", "mineral face caviahue"]
TT_VIDEOS, TT_MAX_VIDEOS_FOR_COMMENTS, TT_COMMENTS_PER_VIDEO = 50, 30, 100
X_TERMS = ["cremascaviahue", '"cremas caviahue"', '"mineral face" caviahue', "caviahue -ski -hotel -resort -cascada"]
X_MAX_ITEMS = 100
FB_POST_URLS = [u.strip() for u in os.environ.get("FACEBOOK_POST_URLS", "").split(",") if u.strip()]

IG_HASHTAG_ACTOR, IG_COMMENTS_ACTOR = "apify/instagram-hashtag-scraper", "apify/instagram-comment-scraper"
FB_COMMENTS_ACTOR = "apify/facebook-comments-scraper"
TT_ACTOR, TT_COMMENTS_ACTOR = "clockworks/tiktok-scraper", "clockworks/tiktok-comments-scraper"
X_ACTOR = "apidojo/tweet-scraper"


# ---------------------------------------------------------------- matching
def norm(s):
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if unicodedata.category(c) != "Mn").lower()


def _rx(term, plural=False):
    """Palabra completa, sin tildes ni mayúsculas; espacios flexibles (cremascaviahue, #cremas-caviahue)."""
    body = r"[\s\-_.]*".join(re.escape(w) for w in norm(term).split())
    return re.compile(rf"(?<![a-z0-9]){body}{'(?:es|s)?' if plural else ''}(?![a-z0-9])")


_KW = [(k, _rx(k)) for k in KEYWORDS]
_EX = [_rx(e, plural=True) for e in EXCLUDED]
_OWN = {norm(a).lstrip("@") for a in OWN_ACCOUNTS}


def find_keywords(text):
    n = norm(text)
    return [k for k, rx in _KW if rx.search(n)]


def has_excluded(text):
    n = norm(text)
    return any(rx.search(n) for rx in _EX)


def is_own(author):
    return norm(author or "").lstrip("@").strip() in _OWN


def keep_post(text, author):
    """Devuelve las keywords halladas si la publicación entra, o None."""
    if is_own(author):
        return None
    kws = find_keywords(text)
    if ONLY_BRAND_TERMS and set(kws) <= WEAK_KEYWORDS:
        return None
    return kws if kws and not has_excluded(text) else None


def keep_comment(text, author, parent_text=""):
    if is_own(author):
        return None
    kws = find_keywords(text)
    if not kws or has_excluded(text):
        return None
    if ONLY_BRAND_TERMS and set(kws) <= WEAK_KEYWORDS:
        return None
    if set(kws) <= WEAK_KEYWORDS and has_excluded(parent_text):
        return None
    return kws


def still_valid(m):
    """Reaplica las reglas actuales a una mención ya guardada."""
    if m.get("type") == "comment":
        return keep_comment(m.get("text", ""), m.get("author"), m.get("post_context", "")) is not None
    return keep_post(m.get("text", ""), m.get("author")) is not None


# ---------------------------------------------------------------- utilidades
def to_iso(v):
    if v in (None, ""):
        return ""
    if isinstance(v, (int, float)):
        try:
            return datetime.fromtimestamp(v, timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            return str(v)
    s = str(v).strip()
    try:
        return datetime.strptime(s, "%a %b %d %H:%M:%S %z %Y").astimezone(timezone.utc).isoformat()
    except ValueError:
        return s


def author_name(v):
    if isinstance(v, dict):
        v = v.get("username") or v.get("userName") or v.get("uniqueId") or v.get("name")
    return str(v or "")


def comment_text(item):
    for key in ("text", "commentText", "message", "body"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def shortcode(url):
    m = re.search(r"/(?:p|reel|tv|video)/([\w-]+)", url or "")
    return m.group(1) if m else (url or "")


def dataset_items(client, run):
    return client.dataset(run["defaultDatasetId"]).iterate_items()


def record(platform, kind, author, text, url, ts, kws, context=""):
    r = {"platform": platform, "type": kind, "author": author, "text": text, "url": url,
         "timestamp": to_iso(ts), "matched": kws}
    if context:
        r["post_context"] = context[:180]
    return r


# ---------------------------------------------------------------- recolectores
def scrape_instagram(client, post_urls=None):
    out, posts = [], {}
    run = client.actor(IG_HASHTAG_ACTOR).call(run_input={"hashtags": IG_HASHTAGS, "resultsLimit": IG_POSTS_PER_HASHTAG})
    for it in dataset_items(client, run):
        url, caption, owner = it.get("url") or it.get("inputUrl") or "", it.get("caption") or "", author_name(it.get("ownerUsername"))
        if url:
            posts.setdefault(shortcode(url), {"url": url, "caption": caption, "owner": owner})
        kws = keep_post(caption, owner)
        if kws:
            out.append(record("instagram", "post_caption", owner, caption, url, it.get("timestamp"), kws))
    for u in post_urls or []:
        posts.setdefault(shortcode(u), {"url": u, "caption": "", "owner": ""})
    # los comentarios se leen en TODOS los posts descubiertos, mencionen o no la marca en el caption
    targets = [p for p in posts.values() if SCAN_OWN_POST_COMMENTS or not is_own(p["owner"])][:IG_MAX_POSTS_FOR_COMMENTS]
    if targets:
        run = client.actor(IG_COMMENTS_ACTOR).call(run_input={"directUrls": [p["url"] for p in targets], "resultsLimit": IG_COMMENTS_PER_POST})
        for c in dataset_items(client, run):
            text, author = comment_text(c), author_name(c.get("ownerUsername") or c.get("owner"))
            post_url = c.get("postUrl") or c.get("inputUrl") or ""
            parent = posts.get(shortcode(post_url), {})
            kws = keep_comment(text, author, parent.get("caption", ""))
            if kws:
                out.append(record("instagram", "comment", author, text, post_url, c.get("timestamp"), kws, parent.get("caption", "")))
    return out


def scrape_facebook(client, post_urls=None):
    post_urls = post_urls or FB_POST_URLS
    if not post_urls:
        print("[facebook] sin URLs (variable FACEBOOK_POST_URLS): se omite")
        return []
    out = []
    run = client.actor(FB_COMMENTS_ACTOR).call(run_input={"startUrls": [{"url": u} for u in post_urls], "resultsLimit": 100})
    for it in dataset_items(client, run):
        text = comment_text(it)
        author = author_name(it.get("profileName") or it.get("authorName") or it.get("author"))
        kws = keep_comment(text, author)
        if kws:
            out.append(record("facebook", "comment", author, text, it.get("facebookUrl") or it.get("postUrl") or it.get("inputUrl") or "",
                              it.get("date") or it.get("timestamp"), kws))
    return out


def scrape_tiktok(client):
    out, videos = [], {}
    run = client.actor(TT_ACTOR).call(run_input={"hashtags": TT_HASHTAGS, "searchQueries": TT_QUERIES, "resultsPerPage": TT_VIDEOS})
    for it in dataset_items(client, run):
        url, text = it.get("webVideoUrl") or it.get("url") or "", it.get("text") or ""
        author = author_name(it.get("authorMeta") or it.get("author"))
        if url:
            videos.setdefault(shortcode(url), {"url": url, "text": text, "owner": author})
        kws = keep_post(text, author)
        if kws:
            out.append(record("tiktok", "video", author, text, url, it.get("createTimeISO") or it.get("createTime"), kws))
    targets = [v for v in videos.values() if SCAN_OWN_POST_COMMENTS or not is_own(v["owner"])][:TT_MAX_VIDEOS_FOR_COMMENTS]
    if targets:
        run = client.actor(TT_COMMENTS_ACTOR).call(run_input={"postURLs": [v["url"] for v in targets], "commentsPerPost": TT_COMMENTS_PER_VIDEO})
        for c in dataset_items(client, run):
            text, author = comment_text(c), author_name(c.get("uniqueId") or c.get("user") or c.get("author"))
            vurl = c.get("videoWebUrl") or c.get("webVideoUrl") or c.get("submittedVideoUrl") or ""
            parent = videos.get(shortcode(vurl), {})
            kws = keep_comment(text, author, parent.get("text", ""))
            if kws:
                out.append(record("tiktok", "comment", author, text, vurl, c.get("createTimeISO") or c.get("createTime"), kws, parent.get("text", "")))
    return out


def scrape_x(client):
    out = []
    run = client.actor(X_ACTOR).call(run_input={"searchTerms": X_TERMS, "maxItems": X_MAX_ITEMS, "sort": "Latest"})
    for it in dataset_items(client, run):  # las respuestas (replies) también vienen en la búsqueda
        text = it.get("fullText") or it.get("text") or ""
        author = author_name(it.get("author") or it.get("user"))
        kws = keep_post(text, author)
        if kws:
            out.append(record("x", "tweet", author, text, it.get("url") or it.get("twitterUrl") or "", it.get("createdAt"), kws))
    return out


# ---------------------------------------------------------------- resultados
def _key(m):
    return (m.get("platform"), m.get("type"), m.get("url"), m.get("author"), norm(m.get("text", ""))[:120])


def save(new, errors=None):
    old = []
    if OUTPUT_FILE.exists():
        old = [m for m in json.loads(OUTPUT_FILE.read_text(encoding="utf-8")).get("matches", []) if still_valid(m)]
    merged = {_key(m): m for m in old + new}  # lo nuevo pisa lo viejo; el historial se conserva
    matches = sorted(merged.values(), key=lambda m: to_iso(m.get("timestamp")), reverse=True)
    data = {"last_run_utc": datetime.now(timezone.utc).isoformat(), "total_matches": len(matches), "matches": matches}
    if errors:
        data["errors"] = errors
    OUTPUT_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


def collect(client):
    new, errors = [], []
    for name, fn in (("instagram", scrape_instagram), ("facebook", scrape_facebook), ("tiktok", scrape_tiktok), ("x", scrape_x)):
        try:
            found = fn(client)
            print(f"[{name}] {len(found)} menciones")
            new += found
        except Exception as e:  # una red caída no frena a las demás
            errors.append(f"{name}: {str(e)[:200]}")
            print(f"[{name}] ERROR: {e}")
    return new, errors


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if "--refilter" in argv:
        data = save([])
        print(f"results.json reaplicado: {data['total_matches']} menciones")
        return 0
    token = os.environ.get("APIFY_TOKEN")
    if not token or ApifyClient is None:
        print("Falta APIFY_TOKEN o instalar apify-client (pip install -r requirements.txt)")
        return 1
    new, errors = collect(ApifyClient(token))
    data = save(new, errors)
    print(f"Listo: {data['total_matches']} menciones en total ({len(new)} de esta corrida)")
    return 1 if len(errors) == 4 else 0  # falla solo si cayeron las 4 redes


def selftest():
    ok = lambda c, m: print(("OK   " if c else "FALLA"), m) or c
    r = [
        ok(keep_post("Mi rutina con #cremascaviahue, qué suave", "ana") is not None, "hashtag de marca"),
        ok(keep_post("Skincare con CREMAS CAVIAHUE", "ana") is not None, "mayúsculas y skincare no se excluye"),
        ok(keep_post("Hoteles en Caviahue", "ana") is None, "plural de hotel excluido"),
        ok(keep_post("Fui a la Cascada de la Usina en Caviahue", "ana") is None, "cascada de la usina excluida"),
        ok(keep_post("#CascadaDeLaUsina #caviahue", "ana") is None, "hashtag pegado excluido"),
        ok(keep_post("Me encanta cremas caviahue", "@CremasCaviahue") is None, "post propio excluido"),
        ok(keep_comment("yo uso mineral face y me encanta", "luz", "Mi viaje a Neuquén, hotel y ski") is not None, "marca en post de turismo: se queda"),
        ok(keep_comment("qué lindo Caviahue", "luz", "Hotel con vista al lago") is None, "caviahue a secas en post de turismo: se descarta"),
        ok(keep_comment("qué lindo Caviahue", "luz", "Rutina de la mañana") is not None, "comentario con caviahue en post sin la palabra: se ve"),
        ok(keep_comment("gracias por comprar cremas caviahue", "cremascaviahue", "") is None, "respuesta de tu cuenta excluida"),
    ]
    return 0 if all(r) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
