EXCLUDED_WORDS = [
    "ski",
    "resort",
    "hotel",
    "alojarse",
    "hospedarse",
    "alojamiento",
    "salto del agrio",
    "paisaje",
    "paisajes",
    "destino",
    "turismo",
    "viaje",
    "viajes"
]

KEYWORDS = [
    "caviahue",
    "cremas caviahue",
    "mineral face",
    "cremascaviahue",
    "agua termal"
]


def has_excluded_word(text: str) -> bool:
    if not text:
        return False
    text_lower = text.lower()
    return any(re.search(rf"\b{re.escape(ex)}\b", text_lower) for ex in EXCLUDED_WORDS)


def matches_criteria(text: str) -> bool:
    if not text:
        return False
    if has_excluded_word(text):
        return False
    text_lower = text.lower()
    return any(kw in text_lower for kw in KEYWORDS)


def extract_comment_text(item: dict) -> str:
    for key in ("text", "commentText", "message", "body"):
        val = item.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return ""


def scrape_instagram_hashtags_and_comments(target_hashtags=None, post_urls=None):
    findings = []
    target_hashtags = target_hashtags or ["caviahue", "cremascaviahue", "mineralface"]

    print("[IG] Buscando publicaciones por hashtag...")
    run = client.actor("apify/instagram-hashtag-scraper").call(
        run_input={
            "hashtags": target_hashtags,
            "resultsLimit": 50,
        }
    )

    discovered_posts = {}
    for u in (post_urls or []):
        discovered_posts[u] = {"caption": "", "matched": False}

    for item in client.dataset(get_dataset_id(run)).iterate_items():
        caption = item.get("caption") or ""
        url = item.get("url") or item.get("inputUrl") or ""
        caption_match = matches_criteria(caption)

        if url and url not in discovered_posts:
            discovered_posts[url] = {"caption": caption, "matched": caption_match}

        if caption_match:
            findings.append({
                "platform": "instagram",
                "type": "post_caption",
                "author": item.get("ownerUsername"),
                "text": caption,
                "url": url,
                "timestamp": item.get("timestamp"),
            })

    urls_to_check = list(discovered_posts.keys())[:15]
    if urls_to_check:
        print(f"[IG] Analizando comentarios en {len(urls_to_check)} publicaciones...")
        comments_run = client.actor("apify/instagram-comment-scraper").call(
            run_input={
                "directUrls": urls_to_check,
                "resultsLimit": 100,
            }
        )
        for c in client.dataset(get_dataset_id(comments_run)).iterate_items():
            comment_text = extract_comment_text(c)
            post_url = c.get("postUrl") or c.get("inputUrl") or ""
            parent_info = discovered_posts.get(post_url, {})
            parent_caption = parent_info.get("caption", "")

            # Incluye el comentario si nombra la marca o si el post padre es de la marca
            # (siempre que no tenga palabras excluidas en el comentario ni en el post)
            if has_excluded_word(comment_text) or has_excluded_word(parent_caption):
                continue

            if matches_criteria(comment_text) or matches_criteria(parent_caption):
                findings.append({
                    "platform": "instagram",
                    "type": "comment",
                    "author": c.get("ownerUsername") or c.get("owner"),
                    "text": comment_text,
                    "post_caption_context": parent_caption[:180],
                    "url": post_url,
                    "timestamp": c.get("timestamp"),
                })

    return findings


def scrape_facebook_comments(post_urls):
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
    for item in client.dataset(get_dataset_id(run)).iterate_items():
        comment_text = extract_comment_text(item)
        if matches_criteria(comment_text):
            findings.append({
                "platform": "facebook",
                "type": "comment",
                "author": item.get("profileName") or item.get("authorName"),
                "text": comment_text,
                "url": item.get("facebookUrl") or item.get("postUrl") or item.get("inputUrl"),
                "timestamp": item.get("date") or item.get("timestamp"),
            })
    return findings
