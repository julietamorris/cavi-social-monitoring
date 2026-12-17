import os
import json
import re
from datetime import datetime, timezone
from apify_client import ApifyClient

# Configuración de palabras clave y exclusiones
KEYWORDS = [
    "caviahue",
    "cremas caviahue",
    "mineral face",
    "cremascaviahue",
]

EXCLUDED_WORDS = [
    "ski",
    "resort",
    "hotel",
]

# Inicializar cliente de Apify (token guardado en GitHub Secrets)
APIFY_TOKEN = os.getenv("APIFY_API_TOKEN")
if not APIFY_TOKEN:
    raise ValueError("Falta la variable de entorno APIFY_API_TOKEN")

client = ApifyClient(APIFY_TOKEN)


def matches_criteria(text: str) -> bool:
    """Devuelve True si contiene alguna keyword y NO contiene exclusiones."""
    if not text:
        return False
    text_lower = text.lower()

    # Descartar si contiene palabras excluidas (ej. turismo)
    for excluded in EXCLUDED_WORDS:
        if re.search(rf"\b{re.escape(excluded)}\b", text_lower):
            return False

    # Aceptar si contiene alguna de las palabras clave
    for kw in KEYWORDS:
        if kw in text_lower:
            return True

    return False


def scrape_instagram_hashtags_and_comments(target_hashtags=None, post_urls=None):
    """Extrae posts por hashtag/keyword y comentarios de URLs específicas de IG."""
    findings = []
    target_hashtags = target_hashtags or ["caviahue", "cremascaviahue", "mineralface"]

    print("[IG] Buscando publicaciones por hashtag...")
    run = client.actor("apify/instagram-hashtag-scraper").call(
        run_input={
            "hashtags": target_hashtags,
            "resultsLimit": 50,
        }
    )

    discovered_urls = list(post_urls or [])
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        caption = item.get("caption", "")
        url = item.get("url", "")
        if url:
            discovered_urls.append(url)
        if matches_criteria(caption):
            findings.append({
                "platform": "instagram",
                "type": "post_caption",
                "author": item.get("ownerUsername"),
                "text": caption,
                "url": url,
                "timestamp": item.get("timestamp"),
            })

    # Extraer comentarios de los posts encontrados + URLs de terceros definidas
    if discovered_urls:
        print(f"[IG] Analizando comentarios en {len(discovered_urls)} publicaciones...")
        comments_run = client.actor("apify/instagram-comment-scraper").call(
            run_input={
                "directUrls": discovered_urls[:20],  # Límite por ejecución
                "resultsLimit": 100,
            }
        )
        for c in client.dataset(comments_run["defaultDatasetId"]).iterate_items():
            text = c.get("text", "")
            if matches_criteria(text):
                findings.append({
                    "platform": "instagram",
                    "type": "comment",
                    "author": c.get("ownerUsername"),
                    "text": text,
                    "url": c.get("postUrl"),
                    "timestamp": c.get("timestamp"),
                })

    return findings


def scrape_tiktok():
    """Busca videos y comentarios en TikTok."""
    findings = []
    print("[TikTok] Buscando videos por palabra clave...")
    run = client.actor("clockworks/tiktok-scraper").call(
        run_input={
            "searchQueries": ["cremas caviahue", "mineral face caviahue"],
            "resultsPerPage": 30,
            "shouldDownloadVideos": False,
        }
    )
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        text = item.get("text", "")
        if matches_criteria(text):
            findings.append({
                "platform": "tiktok",
                "type": "video",
                "author": item.get("authorMeta", {}).get("name"),
                "text": text,
                "url": item.get("webVideoUrl"),
                "timestamp": item.get("createTimeISO"),
            })
    return findings


def scrape_facebook_comments(post_urls):
    """Extrae comentarios de publicaciones públicas de Facebook."""
    findings = []
    if not post_urls:
        return findings

    print("[Facebook] Analizando comentarios en posts...")
    run = client.actor("apify/facebook-comments-scraper").call(
        run_input={
            "startUrls": [{"url": u} for u in post_urls],
            "resultsLimit": 100,
        }
    )
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        text = item.get("text", "")
        if matches_criteria(text):
            findings.append({
                "platform": "facebook",
                "type": "comment",
                "author": item.get("profileName"),
                "text": text,
                "url": item.get("facebookUrl"),
                "timestamp": item.get("date"),
            })
    return findings


def scrape_x_tweets():
    """Busca tweets públicos excluyendo términos de turismo."""
    findings = []
    print("[X/Twitter] Buscando tweets...")
    query = '("caviahue" OR "cremas caviahue" OR "mineral face" OR "cremascaviahue") -ski -resort -hotel'
    run = client.actor("apidojo/tweet-scraper").call(
        run_input={
            "searchTerms": [query],
            "maxItems": 50,
            "sort": "Latest",
        }
    )
    for item in client.dataset(run["defaultDatasetId"]).iterate_items():
        text = item.get("text", "")
        if matches_criteria(text):
            findings.append({
                "platform": "x",
                "type": "tweet",
                "author": item.get("author", {}).get("userName"),
                "text": text,
                "url": item.get("url"),
                "timestamp": item.get("createdAt"),
            })
    return findings


def main():
    # URLs opcionales de terceros (ej. reseñas de influencers o grupos)
    target_ig_posts = [
        # "https://www.instagram.com/p/CODIGO_DEL_POST/",
    ]
    target_fb_posts = [
        # "https://www.facebook.com/pagina/posts/ID_DEL_POST",
    ]

    all_results = []
    all_results.extend(scrape_instagram_hashtags_and_comments(post_urls=target_ig_posts))
    all_results.extend(scrape_tiktok())
    all_results.extend(scrape_facebook_comments(target_fb_posts))
    all_results.extend(scrape_x_tweets())

    output = {
        "last_run_utc": datetime.now(timezone.utc).isoformat(),
        "total_matches": len(all_results),
        "matches": all_results,
    }

    with open("results.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

    print(f"Finalizado. Se encontraron {len(all_results)} menciones relevantes.")


if __name__ == "__main__":
    main()
