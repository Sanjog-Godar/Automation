"""
Basic functionality tests for MultiGrab.
"""
import sys
from pathlib import Path

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent))

from models import VideoItem, DownloadStatus
from utils import parse_urls, deduplicate_urls, is_valid_url, detect_platform, format_bytes, format_duration
from downloader import get_available_qualities, find_closest_quality, QualityOption


def test_url_parsing():
    """Test URL parsing functionality."""
    print("Testing URL parsing...")
    
    # Test single URL
    text = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    urls = parse_urls(text)
    assert len(urls) == 1
    assert urls[0] == text
    print("  ✓ Single URL")
    
    # Test multiple URLs with newlines
    text = """
    https://www.youtube.com/watch?v=dQw4w9WgXcQ
    https://www.instagram.com/p/example/
    https://www.tiktok.com/@user/video/123
    """
    urls = parse_urls(text)
    assert len(urls) == 3
    print("  ✓ Multiple URLs with newlines")
    
    # Test comma-separated
    text = "https://youtube.com/1, https://youtube.com/2, https://youtube.com/3"
    urls = parse_urls(text)
    assert len(urls) == 3
    print("  ✓ Comma-separated URLs")
    
    # Test space-separated
    text = "https://youtube.com/1 https://youtube.com/2 https://youtube.com/3"
    urls = parse_urls(text)
    assert len(urls) == 3
    print("  ✓ Space-separated URLs")
    
    print("  All URL parsing tests passed!\n")


def test_url_validation():
    """Test URL validation."""
    print("Testing URL validation...")
    
    assert is_valid_url("https://www.youtube.com/watch?v=123")
    assert is_valid_url("http://example.com/video")
    assert not is_valid_url("not a url")
    assert not is_valid_url("ftp://example.com")
    assert not is_valid_url("")
    
    print("  ✓ All URL validation tests passed!\n")


def test_url_deduplication():
    """Test URL deduplication."""
    print("Testing URL deduplication...")
    
    urls = [
        "https://youtube.com/1",
        "https://youtube.com/2",
        "https://youtube.com/1",  # Duplicate
        "HTTPS://YOUTUBE.COM/1",  # Case variation
        "https://youtube.com/3"
    ]
    
    unique = deduplicate_urls(urls)
    assert len(unique) == 3
    print(f"  ✓ Removed duplicates: {len(urls)} -> {len(unique)}\n")


def test_platform_detection():
    """Test platform detection."""
    print("Testing platform detection...")
    
    tests = [
        ("https://www.youtube.com/watch?v=123", "YouTube"),
        ("https://youtu.be/123", "YouTube"),
        ("https://www.instagram.com/p/123/", "Instagram"),
        ("https://www.tiktok.com/@user/video/123", "TikTok"),
        ("https://twitter.com/user/status/123", "Twitter"),
        ("https://x.com/user/status/123", "Twitter"),
        ("https://www.facebook.com/watch?v=123", "Facebook"),
        ("https://www.reddit.com/r/videos/123", "Reddit"),
        ("https://www.pinterest.com/pin/123", "Pinterest"),
        ("https://vimeo.com/123", "Vimeo"),
        ("https://example.com/video", "Unknown"),
    ]
    
    for url, expected in tests:
        result = detect_platform(url)
        assert result == expected, f"Expected {expected}, got {result} for {url}"
        print(f"  ✓ {expected}")
    
    print("  All platform detection tests passed!\n")


def test_formatting():
    """Test formatting functions."""
    print("Testing formatting functions...")
    
    # Test byte formatting
    assert format_bytes(0) == "Unknown"
    assert format_bytes(500) == "500.0 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_bytes(1024 * 1024) == "1.0 MB"
    assert format_bytes(1024 * 1024 * 1024) == "1.0 GB"
    print("  ✓ Byte formatting")
    
    # Test duration formatting
    assert format_duration(0) == "Unknown"
    assert format_duration(30) == "0:30"
    assert format_duration(90) == "1:30"
    assert format_duration(3661) == "1:01:01"
    print("  ✓ Duration formatting")
    
    print("  All formatting tests passed!\n")


def test_video_item():
    """Test VideoItem dataclass."""
    print("Testing VideoItem...")
    
    video = VideoItem(url="https://youtube.com/watch?v=123")
    assert video.status == DownloadStatus.PENDING
    assert video.include == True
    assert video.retry_count == 0
    assert video.can_retry() == True
    
    video.retry_count = 3
    assert video.can_retry() == False
    
    print("  ✓ VideoItem creation and methods")
    
    # Test to_dict
    data = video.to_dict()
    assert 'url' in data
    assert 'status' in data
    print("  ✓ VideoItem serialization")
    
    print("  All VideoItem tests passed!\n")


def test_quality_selection():
    """Test quality selection functions."""
    print("Testing quality selection...")
    
    # Mock format data
    mock_formats = [
        {'height': 1080, 'ext': 'mp4', 'vcodec': 'h264', 'width': 1920},
        {'height': 720, 'ext': 'mp4', 'vcodec': 'h264', 'width': 1280},
        {'height': 480, 'ext': 'mp4', 'vcodec': 'h264', 'width': 854},
        {'vcodec': 'none', 'ext': 'm4a'},  # Audio only, should be skipped
    ]
    
    qualities = get_available_qualities(mock_formats)
    
    # Should have "Best available" + 3 video qualities
    assert len(qualities) >= 3
    assert qualities[0].label == "Best available"
    print(f"  ✓ Found {len(qualities)} quality options")
    
    # Test finding closest quality
    closest = find_closest_quality(qualities, "1080p")
    assert closest is not None
    print("  ✓ Found closest quality match")
    
    print("  All quality selection tests passed!\n")


def main():
    """Run all tests."""
    print("=" * 60)
    print("MultiGrab Basic Functionality Tests")
    print("=" * 60)
    print()
    
    try:
        test_url_parsing()
        test_url_validation()
        test_url_deduplication()
        test_platform_detection()
        test_formatting()
        test_video_item()
        test_quality_selection()
        
        print("=" * 60)
        print("✓ All tests passed!")
        print("=" * 60)
        return 0
    
    except AssertionError as e:
        print(f"\n✗ Test failed: {e}")
        return 1
    except Exception as e:
        print(f"\n✗ Unexpected error: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
