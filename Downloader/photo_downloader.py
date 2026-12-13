"""
Photo and multi-image extraction and downloading for MultiGrab.
Supports direct image URLs, Pinterest photo pins, Instagram photo/carousel posts,
and general OpenGraph/webpage images.
"""
import html
import mimetypes
import os
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import requests

from utils import detect_platform, sanitize_filename


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".avif", ".tiff"}

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/*,*/*;q=0.8",
}

CONTENT_TYPE_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
    "image/avif": ".avif",
    "image/tiff": ".tiff",
}


def is_direct_image_url(url: str) -> bool:
    """Return True if the URL path clearly points to an image file."""
    try:
        parsed = urlparse(url)
        path_lower = parsed.path.lower()
        if any(path_lower.endswith(ext) for ext in IMAGE_EXTENSIONS):
            return True
        host = parsed.netloc.lower()
        if "i.pinimg.com" in host or "i.redd.it" in host or "pbs.twimg.com/media" in url.lower():
            return True
    except Exception:
        pass
    return False


def _guess_extension(url: str, content_type: Optional[str] = None) -> str:
    """Determine a safe image file extension from Content-Type or URL path."""
    if content_type:
        ct_clean = content_type.split(";")[0].strip().lower()
        if ct_clean in CONTENT_TYPE_EXT:
            return CONTENT_TYPE_EXT[ct_clean]
        guessed = mimetypes.guess_extension(ct_clean)
        if guessed and guessed.lower() in IMAGE_EXTENSIONS:
            return ".jpg" if guessed.lower() == ".jpe" else guessed.lower()

    path_lower = urlparse(url).path.lower()
    for ext in IMAGE_EXTENSIONS:
        if path_lower.endswith(ext):
            return ext
    return ".jpg"


def _filename_from_url(url: str) -> str:
    """Extract a clean stem title from a URL path."""
    path = urlparse(url).path.rstrip("/")
    if not path:
        return "photo"
    name = Path(path).stem
    return sanitize_filename(name) if name else "photo"


def _extract_meta_tag(page_html: str, prop_or_name: str) -> Optional[str]:
    """Extract content from an HTML <meta property='...' content='...'> tag."""
    patterns = [
        rf'<meta[^>]+(?:property|name)=["\']{re.escape(prop_or_name)}["\'][^>]+content=["\']([^"\']+)["\']',
        rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\']{re.escape(prop_or_name)}["\']',
    ]
    for pat in patterns:
        match = re.search(pat, page_html, re.IGNORECASE)
        if match:
            return html.unescape(match.group(1)).strip()
    return None


BAD_IMAGE_PATTERNS = (
    "static.cdninstagram.com",
    "/rsrc.php/",
    "favicon",
    "apple-touch-icon",
    "site-logo",
    "brand-logo",
    "og-logo",
    "default_profile",
)


def _is_placeholder_image(img_url: str) -> bool:
    """Return True if the URL looks like a site logo, icon, or placeholder."""
    lower = img_url.lower()
    return any(pat in lower for pat in BAD_IMAGE_PATTERNS)


def _extract_instagram_photos(url: str) -> Optional[Dict[str, Any]]:
    """Extract photo or carousel image URLs from an Instagram post."""
    from platform_downloaders import InstagramDownloader

    shortcode = InstagramDownloader._extract_shortcode(url)
    if not shortcode:
        return None

    media_id = InstagramDownloader._shortcode_to_media_id(shortcode)
    if media_id:
        for host in ("https://i.instagram.com", "https://www.instagram.com"):
            try:
                resp = requests.get(
                    f"{host}/api/v1/media/{media_id}/info/",
                    headers=InstagramDownloader._headers(),
                    timeout=15,
                )
                if resp.status_code != 200:
                    continue
                items = resp.json().get("items") or []
                if not items:
                    continue
                media_node = items[0]
                nodes = media_node.get("carousel_media") or [media_node]
                image_urls: List[str] = []
                for node in nodes:
                    candidates = (node.get("image_versions2") or {}).get("candidates") or []
                    if candidates:
                        best = max(candidates, key=lambda c: (c.get("width") or 0) * (c.get("height") or 0))
                        if best.get("url") and not _is_placeholder_image(best["url"]):
                            image_urls.append(best["url"])
                if image_urls:
                    caption_obj = media_node.get("caption") or {}
                    title = caption_obj.get("text") or f"Instagram photo {shortcode}"
                    return {
                        "title": title[:120],
                        "platform": "Instagram",
                        "image_urls": image_urls,
                        "thumbnail_url": image_urls[0],
                    }
            except Exception:
                continue

    # Fallback: Instagram embed page (often serves the actual post image without login)
    try:
        embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned/"
        resp = requests.get(embed_url, headers=DEFAULT_HEADERS, timeout=15)
        if resp.status_code == 200:
            embed_html = resp.text
            img_match = re.search(
                r'<img[^>]+class=["\'][^"\']*EmbeddedMediaImage[^"\']*["\'][^>]+src=["\']([^"\']+)["\']',
                embed_html,
                re.IGNORECASE,
            ) or re.search(
                r'"display_url"\s*:\s*"([^"]+)"',
                embed_html,
            )
            if img_match:
                img_url = html.unescape(img_match.group(1)).replace("\\u0026", "&").replace("\\/", "/")
                if not _is_placeholder_image(img_url):
                    return {
                        "title": f"Instagram photo {shortcode}",
                        "platform": "Instagram",
                        "image_urls": [img_url],
                        "thumbnail_url": img_url,
                    }
    except Exception:
        pass

    return None


def _extract_pinterest_photo(url: str, page_html: str) -> Optional[Dict[str, Any]]:
    """Extract the highest-resolution image URL for the specific Pinterest pin."""
    title = _extract_meta_tag(page_html, "og:title") or "Pinterest photo"

    # 1. Prefer Pinterest's embedded JSON original image for this pin
    json_orig = re.search(
        r'"orig"\s*:\s*\{[^}]*"url"\s*:\s*"(https://i\.pinimg\.com/originals/[^"]+)"',
        page_html,
    )
    img_url: Optional[str] = json_orig.group(1) if json_orig else None

    # 2. Otherwise use og:image and upgrade /736x/ or /564x/ to /originals/ if available
    if not img_url:
        og_img = _extract_meta_tag(page_html, "og:image")
        if og_img and not _is_placeholder_image(og_img):
            img_url = og_img
            if "i.pinimg.com" in img_url:
                upgraded = re.sub(r'/\d+x/', '/originals/', img_url)
                if upgraded != img_url:
                    try:
                        head = requests.head(upgraded, headers=DEFAULT_HEADERS, timeout=8, allow_redirects=True)
                        if head.status_code == 200 and (head.headers.get("Content-Type") or "").startswith("image/"):
                            img_url = upgraded
                    except Exception:
                        pass

    if not img_url or _is_placeholder_image(img_url):
        return None

    return {
        "title": title[:120],
        "platform": "Pinterest",
        "image_urls": [img_url],
        "thumbnail_url": img_url,
    }


def extract_photo_info(url: str, settings: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """
    Extract metadata and direct image URL(s) for a photo or multi-photo post.
    Returns None if no downloadable image could be found.
    """
    platform = detect_platform(url)

    # 1. Direct image URL check
    if is_direct_image_url(url):
        filesize = None
        try:
            head = requests.head(url, headers=DEFAULT_HEADERS, timeout=10, allow_redirects=True)
            if head.status_code == 200:
                cl = head.headers.get("Content-Length")
                if cl and cl.isdigit():
                    filesize = int(cl)
        except Exception:
            pass

        return {
            "title": _filename_from_url(url),
            "platform": platform if platform != "Unknown" else "Image",
            "image_urls": [url],
            "thumbnail_url": url,
            "filesize": filesize,
        }

    # 2. Instagram photo / carousel (do not fall through to generic og:image, which returns the IG app icon)
    if platform == "Instagram":
        return _extract_instagram_photos(url)

    # 3. Fetch URL and inspect Content-Type or HTML meta tags
    try:
        resp = requests.get(url, headers=DEFAULT_HEADERS, timeout=15, allow_redirects=True, stream=True)
        if resp.status_code != 200:
            return None

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if ctype.startswith("image/"):
            cl = resp.headers.get("Content-Length")
            filesize = int(cl) if cl and cl.isdigit() else None
            resp.close()
            return {
                "title": _filename_from_url(resp.url or url),
                "platform": platform if platform != "Unknown" else "Image",
                "image_urls": [resp.url or url],
                "thumbnail_url": resp.url or url,
                "filesize": filesize,
            }

        # Read up to 2MB of HTML for metadata extraction
        content_bytes = resp.raw.read(2 * 1024 * 1024, decode_content=True) if resp.raw else resp.content
        resp.close()
        page_html = content_bytes.decode("utf-8", errors="replace")

        if platform == "Pinterest":
            pin_info = _extract_pinterest_photo(url, page_html)
            if pin_info:
                return pin_info

        og_image = _extract_meta_tag(page_html, "og:image") or _extract_meta_tag(page_html, "twitter:image")
        if og_image:
            full_img_url = urljoin(resp.url or url, og_image)
            if _is_placeholder_image(full_img_url):
                return None
            title = (
                _extract_meta_tag(page_html, "og:title")
                or _extract_meta_tag(page_html, "twitter:title")
                or _filename_from_url(full_img_url)
            )
            return {
                "title": title[:120],
                "platform": platform if platform != "Unknown" else "Web Image",
                "image_urls": [full_img_url],
                "thumbnail_url": full_img_url,
                "filesize": None,
            }
    except Exception:
        return None

    return None


def _unique_output_path(folder: Path, stem: str, ext: str) -> Path:
    """Return a non-overwriting destination path inside `folder`."""
    candidate = folder / f"{stem}{ext}"
    idx = 1
    while candidate.exists():
        candidate = folder / f"{stem}_{idx}{ext}"
        idx += 1
    return candidate


def download_photos(
    image_urls: List[str],
    title: str,
    download_folder: str,
    progress_callback: Optional[Callable[[int, int, Optional[float]], None]] = None,
    cancel_event: Optional[threading.Event] = None,
) -> List[str]:
    """
    Download one or more image URLs to `download_folder`.
    Returns list of saved file paths.
    """
    dest_dir = Path(download_folder)
    dest_dir.mkdir(parents=True, exist_ok=True)

    base_stem = sanitize_filename(title or "photo")
    saved_paths: List[str] = []
    total_count = len(image_urls)

    for idx, img_url in enumerate(image_urls, start=1):
        if cancel_event and cancel_event.is_set():
            raise InterruptedError("Download cancelled by user")

        with requests.get(img_url, headers=DEFAULT_HEADERS, timeout=30, stream=True) as resp:
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code} downloading image")

            ext = _guess_extension(img_url, resp.headers.get("Content-Type"))
            stem = f"{base_stem}_{idx}" if total_count > 1 else base_stem
            out_path = _unique_output_path(dest_dir, stem, ext)

            cl = resp.headers.get("Content-Length")
            total_bytes = int(cl) if cl and cl.isdigit() else 0
            downloaded = 0
            start_t = time.monotonic()

            with open(out_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=65536):
                    if cancel_event and cancel_event.is_set():
                        f.close()
                        out_path.unlink(missing_ok=True)
                        raise InterruptedError("Download cancelled by user")
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        if progress_callback:
                            elapsed = max(time.monotonic() - start_t, 0.001)
                            speed = downloaded / elapsed
                            progress_callback(downloaded, total_bytes or downloaded, speed)

            if downloaded == 0:
                out_path.unlink(missing_ok=True)
                raise RuntimeError("Downloaded image file is empty")

            saved_paths.append(str(out_path))

    return saved_paths
