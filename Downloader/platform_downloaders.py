"""
Platform-specific downloaders for Instagram, TikTok, etc.
Uses free services that don't require authentication.
"""
import requests
import re
import json
from typing import Optional, Dict, Any
from pathlib import Path


class InstagramDownloader:
    """
    Download public Instagram reels/posts without a logged-in session.

    Instagram only serves media to clients that look like its own app or a
    real browser, and it stopped including video URLs in page HTML entirely
    (the embed pages are an empty JS shell now). The route that still works
    for public posts is the private media API, addressed by the numeric media
    ID that is base64-decoded from the post's shortcode.

    This is best effort: Instagram rate-limits unauthenticated requests per
    IP, so cookies (Settings) remain the reliable option.
    """

    APP_ID = "936619743392459"
    MOBILE_UA = (
        "Instagram 219.0.0.12.117 Android (30/11; 420dpi; 1080x2214; "
        "samsung; SM-G991B; o1s; exynos2100; en_US; 349103693)"
    )
    SHORTCODE_ALPHABET = (
        "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    )

    @staticmethod
    def download(url: str, output_path: str) -> bool:
        """
        Download an Instagram video using public, no-login methods.

        Args:
            url: Instagram URL
            output_path: Where to save the video

        Returns:
            True if successful, False otherwise
        """
        try:
            shortcode = InstagramDownloader._extract_shortcode(url)
            if not shortcode:
                return False

            # Method 1: private media API (all renditions, no login needed
            # for public posts when the IP is not rate-limited)
            for media_url in InstagramDownloader._fetch_media_urls(shortcode):
                if InstagramDownloader._download_file(media_url, output_path):
                    return True

            # Method 2: legacy embed page, in case Instagram serves it again
            embed_url = f"https://www.instagram.com/p/{shortcode}/embed/captioned"
            response = requests.get(
                embed_url, headers=InstagramDownloader._headers(), timeout=15
            )
            if response.status_code == 200:
                video_url = InstagramDownloader._extract_video_url(response.text)
                if video_url and InstagramDownloader._download_file(video_url, output_path):
                    return True

            return False

        except Exception as e:
            print(f"Instagram download error: {e}")
            return False

    @staticmethod
    def _headers() -> Dict[str, str]:
        """Headers that make the request look like the Instagram app."""
        return {
            'User-Agent': InstagramDownloader.MOBILE_UA,
            'X-IG-App-ID': InstagramDownloader.APP_ID,
            'Accept': '*/*',
            'Referer': 'https://www.instagram.com/',
        }

    @staticmethod
    def _shortcode_to_media_id(shortcode: str) -> Optional[int]:
        """
        Convert a shortcode to the numeric media ID via base64 decoding.

        Args:
            shortcode: The code from the URL, e.g. DgDNAXQoaJB

        Returns:
            Numeric media ID, or None if the shortcode is not valid
        """
        media_id = 0
        alphabet = InstagramDownloader.SHORTCODE_ALPHABET
        for char in shortcode:
            index = alphabet.find(char)
            if index < 0:
                return None
            media_id = media_id * 64 + index
        return media_id or None

    @staticmethod
    def _fetch_media_urls(shortcode: str) -> list:
        """
        Ask Instagram's media API for the post's video renditions.

        Args:
            shortcode: Instagram shortcode

        Returns:
            List of video URLs, highest resolution first (empty if unavailable)
        """
        media_id = InstagramDownloader._shortcode_to_media_id(shortcode)
        if not media_id:
            return []

        for host in ('https://i.instagram.com', 'https://www.instagram.com'):
            try:
                response = requests.get(
                    f"{host}/api/v1/media/{media_id}/info/",
                    headers=InstagramDownloader._headers(),
                    timeout=15,
                )
                if response.status_code != 200:
                    continue

                items = response.json().get('items') or []
                if not items:
                    continue

                media_node = items[0]
                # Carousels keep the videos in carousel_media
                nodes = [media_node] + (media_node.get('carousel_media') or [])

                versions = []
                for node in nodes:
                    versions.extend(node.get('video_versions') or [])

                versions.sort(key=lambda v: v.get('width') or 0, reverse=True)
                urls = [v['url'] for v in versions if v.get('url')]
                if urls:
                    return urls

            except Exception:
                continue

        return []

    @staticmethod
    def _download_file(url: str, output_path: str) -> bool:
        """
        Stream a media URL to disk.

        Args:
            url: Direct media URL
            output_path: Destination file

        Returns:
            True if a non-empty file was written
        """
        try:
            with requests.get(
                url, headers=InstagramDownloader._headers(), timeout=60, stream=True
            ) as response:
                if response.status_code != 200:
                    return False

                written = 0
                with open(output_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=65536):
                        if chunk:
                            f.write(chunk)
                            written += len(chunk)

                if written == 0:
                    Path(output_path).unlink(missing_ok=True)
                    return False
                return True

        except Exception as e:
            print(f"Instagram download error: {e}")
            return False

    @staticmethod
    def _extract_shortcode(url: str) -> Optional[str]:
        """Extract Instagram shortcode from URL."""
        patterns = [
            r'instagram\.com/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)',
            r'instagram\.com/[^/]+/(?:p|reel|reels)/([A-Za-z0-9_-]+)',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, url)
            if match:
                return match.group(1)
        
        return None
    
    @staticmethod
    def _extract_video_url(html: str) -> Optional[str]:
        """Extract video URL from Instagram embed page."""
        # Look for video URL in various formats
        patterns = [
            r'"video_url":"([^"]+)"',
            r'<video[^>]+src="([^"]+)"',
            r'videoUrl":"([^"]+)"',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, html)
            if match:
                return match.group(1).replace('\\u0026', '&')
        
        return None


class TikTokDownloader:
    """Download TikTok videos without authentication."""
    
    @staticmethod
    def download(url: str, output_path: str) -> bool:
        """
        Download TikTok video using free public methods.
        
        Args:
            url: TikTok URL
            output_path: Where to save the video
        
        Returns:
            True if successful, False otherwise
        """
        try:
            # TikTok often works with yt-dlp, but as backup:
            # We can use TikTok's oEmbed API
            
            headers = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'
            }
            
            # Try to get video without watermark
            response = requests.get(url, headers=headers, timeout=15, allow_redirects=True)
            
            if response.status_code == 200:
                # Extract video URL from page
                video_url = TikTokDownloader._extract_video_url(response.text)
                
                if video_url:
                    # Download the video
                    video_response = requests.get(video_url, headers=headers, timeout=30)
                    
                    if video_response.status_code == 200:
                        with open(output_path, 'wb') as f:
                            f.write(video_response.content)
                        return True
            
            return False
        
        except Exception as e:
            print(f"TikTok download error: {e}")
            return False
    
    @staticmethod
    def _extract_video_url(html: str) -> Optional[str]:
        """Extract video URL from TikTok page."""
        patterns = [
            r'"downloadAddr":"([^"]+)"',
            r'"playAddr":"([^"]+)"',
            r'<video[^>]+src="([^"]+)"',
        ]
        
        for pattern in patterns:
            match = re.search(pattern, html)
            if match:
                url = match.group(1)
                # Decode escaped characters
                url = url.encode('utf-8').decode('unicode_escape')
                return url
        
        return None


def get_platform_downloader(platform: str):
    """
    Get the appropriate platform-specific downloader.
    
    Args:
        platform: Platform name (e.g., 'Instagram', 'TikTok')
    
    Returns:
        Downloader class or None
    """
    downloaders = {
        'Instagram': InstagramDownloader,
        'TikTok': TikTokDownloader,
    }
    
    return downloaders.get(platform)


def try_platform_specific_download(url: str, platform: str, output_path: str) -> bool:
    """
    Try to download using platform-specific downloader.
    
    Args:
        url: Video URL
        platform: Platform name
        output_path: Where to save the video
    
    Returns:
        True if successful, False otherwise
    """
    downloader_class = get_platform_downloader(platform)
    
    if downloader_class:
        try:
            return downloader_class.download(url, output_path)
        except Exception as e:
            print(f"Platform-specific download failed: {e}")
            return False
    
    return False
