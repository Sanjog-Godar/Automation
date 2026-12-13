"""
Utility functions for MultiGrab.
"""
import re
import shutil
from typing import List, Optional, Tuple
from urllib.parse import urlparse


def parse_urls(text: str) -> List[str]:
    """
    Parse URLs from text input.
    Supports newlines, commas, and spaces as separators.
    
    Args:
        text: Raw text containing URLs
    
    Returns:
        List of extracted URLs
    """
    # Replace commas and multiple spaces with newlines
    text = text.replace(',', '\n').replace('\t', '\n')
    
    # Split by newlines and spaces
    lines = text.split('\n')
    urls = []
    
    for line in lines:
        # Further split by spaces in case multiple URLs on one line
        parts = line.strip().split()
        for part in parts:
            if part and is_valid_url(part):
                urls.append(part)
    
    return urls


def is_valid_url(url: str) -> bool:
    """
    Check if a string is a valid URL.
    
    Args:
        url: String to validate
    
    Returns:
        True if valid URL, False otherwise
    """
    try:
        result = urlparse(url)
        return all([result.scheme, result.netloc]) and result.scheme in ['http', 'https']
    except Exception:
        return False


def deduplicate_urls(urls: List[str]) -> List[str]:
    """
    Remove duplicate URLs while preserving order.
    
    Args:
        urls: List of URLs
    
    Returns:
        List with duplicates removed
    """
    seen = set()
    result = []
    
    for url in urls:
        # Normalize URL for comparison
        normalized = url.lower().strip()
        if normalized not in seen:
            seen.add(normalized)
            result.append(url)
    
    return result


def detect_platform(url: str) -> str:
    """
    Detect the platform from a URL.
    
    Args:
        url: Video URL
    
    Returns:
        Platform name (e.g., 'YouTube', 'Instagram', 'TikTok', 'Unknown')
    """
    url_lower = url.lower()
    
    if 'youtube.com' in url_lower or 'youtu.be' in url_lower:
        return 'YouTube'
    elif 'instagram.com' in url_lower:
        return 'Instagram'
    elif 'tiktok.com' in url_lower:
        return 'TikTok'
    elif 'twitter.com' in url_lower or 'x.com' in url_lower:
        return 'Twitter'
    elif 'facebook.com' in url_lower or 'fb.watch' in url_lower:
        return 'Facebook'
    elif 'reddit.com' in url_lower:
        return 'Reddit'
    elif 'pinterest.com' in url_lower or 'pin.it' in url_lower:
        return 'Pinterest'
    elif 'vimeo.com' in url_lower:
        return 'Vimeo'
    elif 'dailymotion.com' in url_lower:
        return 'Dailymotion'
    elif 'twitch.tv' in url_lower:
        return 'Twitch'
    else:
        return 'Unknown'


def check_ffmpeg_installed() -> Tuple[bool, Optional[str]]:
    """
    Check if FFmpeg is installed and available.
    
    Returns:
        Tuple of (is_installed, path_or_none)
    """
    ffmpeg_path = shutil.which('ffmpeg')
    return (ffmpeg_path is not None, ffmpeg_path)


def format_bytes(bytes_value: Optional[int]) -> str:
    """
    Format bytes to human-readable string.
    
    Args:
        bytes_value: Number of bytes
    
    Returns:
        Formatted string (e.g., '1.5 GB', '234 MB')
    """
    if bytes_value is None or bytes_value == 0:
        return "Unknown"
    
    units = ['B', 'KB', 'MB', 'GB', 'TB']
    unit_index = 0
    size = float(bytes_value)
    
    while size >= 1024 and unit_index < len(units) - 1:
        size /= 1024
        unit_index += 1
    
    return f"{size:.1f} {units[unit_index]}"


def format_duration(seconds: Optional[float]) -> str:
    """
    Format duration in seconds to human-readable string.
    
    Args:
        seconds: Duration in seconds
    
    Returns:
        Formatted string (e.g., '1:23:45', '5:30')
    """
    if seconds is None or seconds <= 0:
        return "Unknown"
    
    total_seconds = int(seconds)
    hours = total_seconds // 3600
    minutes = (total_seconds % 3600) // 60
    secs = total_seconds % 60
    
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    else:
        return f"{minutes}:{secs:02d}"


def format_speed(bytes_per_second: Optional[float]) -> str:
    """
    Format download speed to human-readable string.
    
    Args:
        bytes_per_second: Speed in bytes per second
    
    Returns:
        Formatted string (e.g., '5.2 MB/s')
    """
    if bytes_per_second is None or bytes_per_second == 0:
        return "Unknown"
    
    return f"{format_bytes(int(bytes_per_second))}/s"


def format_eta(seconds: Optional[float]) -> str:
    """
    Format ETA in seconds to human-readable string.
    
    Args:
        seconds: ETA in seconds
    
    Returns:
        Formatted string (e.g., '5m 30s', '1h 23m')
    """
    if seconds is None or seconds <= 0:
        return "Unknown"
    
    total_seconds = int(seconds)
    if total_seconds < 60:
        return f"{total_seconds}s"
    elif total_seconds < 3600:
        minutes = total_seconds // 60
        secs = total_seconds % 60
        return f"{minutes}m {secs}s"
    else:
        hours = total_seconds // 3600
        minutes = (total_seconds % 3600) // 60
        return f"{hours}h {minutes}m"


def sanitize_filename(filename: str) -> str:
    """
    Sanitize filename by removing invalid characters.
    
    Args:
        filename: Original filename
    
    Returns:
        Sanitized filename safe for all platforms
    """
    # Remove invalid characters for Windows/Linux/Mac
    invalid_chars = r'[<>:"/\\|?*]'
    sanitized = re.sub(invalid_chars, '_', filename)
    
    # Remove leading/trailing spaces and dots
    sanitized = sanitized.strip('. ')
    
    # Limit length to avoid filesystem issues
    if len(sanitized) > 200:
        sanitized = sanitized[:200]
    
    return sanitized or 'video'
