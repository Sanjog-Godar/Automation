"""
Test script for platform-specific downloaders (Instagram, TikTok).
Tests URL parsing and platform detection without actual downloads.
"""
import sys
from platform_downloaders import (
    InstagramDownloader,
    TikTokDownloader,
    get_platform_downloader,
    try_platform_specific_download
)


def test_instagram_shortcode_extraction():
    """Test Instagram shortcode extraction from various URL formats."""
    print("\n=== Testing Instagram Shortcode Extraction ===")
    
    test_urls = [
        ("https://www.instagram.com/p/ABC123XYZ/", "ABC123XYZ"),
        ("https://www.instagram.com/reel/DEF456UVW/", "DEF456UVW"),
        ("https://instagram.com/p/GHI789RST/", "GHI789RST"),
        ("https://www.instagram.com/reels/JKL012MNO/", "JKL012MNO"),
        ("invalid_url", None),
    ]
    
    all_passed = True
    for url, expected in test_urls:
        result = InstagramDownloader._extract_shortcode(url)
        status = "✓ PASS" if result == expected else "✗ FAIL"
        print(f"{status}: {url}")
        print(f"  Expected: {expected}, Got: {result}")
        if result != expected:
            all_passed = False
    
    return all_passed


def test_platform_downloader_detection():
    """Test platform downloader detection."""
    print("\n=== Testing Platform Downloader Detection ===")
    
    test_cases = [
        ("Instagram", InstagramDownloader),
        ("TikTok", TikTokDownloader),
        ("YouTube", None),
        ("Unknown", None),
    ]
    
    all_passed = True
    for platform, expected_class in test_cases:
        result = get_platform_downloader(platform)
        matches = result == expected_class
        status = "✓ PASS" if matches else "✗ FAIL"
        print(f"{status}: Platform '{platform}'")
        print(f"  Expected: {expected_class}, Got: {result}")
        if not matches:
            all_passed = False
    
    return all_passed


def test_instagram_video_url_extraction():
    """Test Instagram video URL extraction from HTML."""
    print("\n=== Testing Instagram Video URL Extraction ===")
    
    # Test various HTML patterns
    test_cases = [
        ('"video_url":"https://example.com/video.mp4"', "https://example.com/video.mp4"),
        ('<video src="https://example.com/vid2.mp4">', "https://example.com/vid2.mp4"),
        ('videoUrl":"https://example.com/vid3.mp4"', "https://example.com/vid3.mp4"),
        ("no video url here", None),
    ]
    
    all_passed = True
    for html, expected in test_cases:
        result = InstagramDownloader._extract_video_url(html)
        status = "✓ PASS" if result == expected else "✗ FAIL"
        print(f"{status}: HTML pattern")
        print(f"  Expected: {expected}, Got: {result}")
        if result != expected:
            all_passed = False
    
    return all_passed


def test_tiktok_video_url_extraction():
    """Test TikTok video URL extraction from HTML."""
    print("\n=== Testing TikTok Video URL Extraction ===")
    
    test_cases = [
        ('"downloadAddr":"https://example.com/video.mp4"', "https://example.com/video.mp4"),
        ('"playAddr":"https://example.com/vid2.mp4"', "https://example.com/vid2.mp4"),
        ('<video src="https://example.com/vid3.mp4">', "https://example.com/vid3.mp4"),
        ("no video url here", None),
    ]
    
    all_passed = True
    for html, expected in test_cases:
        result = TikTokDownloader._extract_video_url(html)
        status = "✓ PASS" if result == expected else "✗ FAIL"
        print(f"{status}: HTML pattern")
        print(f"  Expected: {expected}, Got: {result}")
        if result != expected:
            all_passed = False
    
    return all_passed


def main():
    """Run all tests."""
    print("=" * 60)
    print("Platform Downloaders Test Suite")
    print("=" * 60)
    
    results = []
    
    # Run tests
    results.append(("Instagram Shortcode Extraction", test_instagram_shortcode_extraction()))
    results.append(("Platform Downloader Detection", test_platform_downloader_detection()))
    results.append(("Instagram Video URL Extraction", test_instagram_video_url_extraction()))
    results.append(("TikTok Video URL Extraction", test_tiktok_video_url_extraction()))
    
    # Summary
    print("\n" + "=" * 60)
    print("TEST SUMMARY")
    print("=" * 60)
    
    passed = sum(1 for _, result in results if result)
    total = len(results)
    
    for name, result in results:
        status = "✓ PASSED" if result else "✗ FAILED"
        print(f"{status}: {name}")
    
    print(f"\nTotal: {passed}/{total} test suites passed")
    
    if passed == total:
        print("\n🎉 All tests passed!")
        return 0
    else:
        print(f"\n❌ {total - passed} test suite(s) failed")
        return 1


if __name__ == "__main__":
    sys.exit(main())
