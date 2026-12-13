"""
yt-dlp wrapper and download management for MultiGrab.
"""
import os
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional, Dict, Any, List, Callable, Tuple
from dataclasses import dataclass

import yt_dlp

from models import VideoItem, DownloadStatus
from utils import format_bytes
from platform_downloaders import try_platform_specific_download
from photo_downloader import is_direct_image_url, extract_photo_info, download_photos


def apply_cookie_options(ydl_opts: Dict[str, Any], settings: Dict[str, Any]) -> None:
    """
    Add cookie options to a yt-dlp options dict, if configured.

    Many sites (Instagram in particular) refuse anonymous requests with
    "login required", so an authenticated cookie source is the fix. A cookie
    file takes precedence over reading cookies straight out of a browser.

    Args:
        ydl_opts: yt-dlp options dictionary to update in place
        settings: Download settings dictionary
    """
    cookies_file = settings.get('cookies_file')
    if cookies_file:
        if Path(cookies_file).is_file():
            ydl_opts['cookiefile'] = cookies_file
            return
        print(f"Cookies file not found, ignoring: {cookies_file}")

    browser = settings.get('cookies_from_browser')
    if browser:
        # yt-dlp expects a tuple: (browser, profile, keyring, container)
        ydl_opts['cookiesfrombrowser'] = (browser,)


@dataclass
class QualityOption:
    """Represents a quality option for download."""
    label: str  # Human-readable label (e.g., "1080p (mp4)")
    format_id: str  # yt-dlp format selector string
    resolution: Optional[str] = None  # e.g., "1920x1080"
    filesize: Optional[int] = None  # Approximate size in bytes
    codec: Optional[str] = None  # Video codec


class DownloadManager:
    """Manages video downloads using yt-dlp with parallel execution."""
    
    def __init__(self, max_workers: int = 3):
        """
        Initialize download manager.
        
        Args:
            max_workers: Maximum number of simultaneous downloads
        """
        self.max_workers = max_workers
        self.executor: Optional[ThreadPoolExecutor] = None
        self.progress_queue: queue.Queue = queue.Queue()
        self.active_downloads: Dict[str, threading.Event] = {}  # url -> cancel_event
        self._last_progress_emit: Dict[str, float] = {}
        self._lock = threading.Lock()
    
    def start(self) -> None:
        """Start the download manager thread pool."""
        if self.executor is None:
            self.executor = ThreadPoolExecutor(max_workers=self.max_workers)
    
    def shutdown(self, wait: bool = True) -> None:
        """
        Shutdown the download manager.
        
        Args:
            wait: Whether to wait for active downloads to complete
        """
        # Cancel all active downloads
        with self._lock:
            for cancel_event in self.active_downloads.values():
                cancel_event.set()
        
        if self.executor is not None:
            self.executor.shutdown(wait=wait)
            self.executor = None
    
    def fetch_metadata(self, video: VideoItem, settings: Dict[str, Any]) -> None:
        """
        Fetch video metadata without downloading.
        Updates the VideoItem in place and sends progress updates via queue.
        
        Args:
            video: VideoItem to fetch metadata for
            settings: Download settings dictionary
        """
        self._send_progress(video.url, {'status': DownloadStatus.FETCHING})
        
        if is_direct_image_url(video.url):
            if self._try_populate_photo_metadata(video, settings):
                return
        
        ydl_opts = {
            'quiet': True,
            'no_warnings': True,
            'extract_flat': False,
            'ignoreerrors': False,
            'socket_timeout': 15,
        }
        
        apply_cookie_options(ydl_opts, settings)
        
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video.url, download=False)
                
                if info is None:
                    raise ValueError("No video information found")
                
                # Handle playlists
                if 'entries' in info:
                    playlist_title = info.get('title', 'Unknown Playlist')
                    playlist_count = len(info['entries'])
                    
                    # Notify about playlist
                    self._send_progress(video.url, {
                        'status': 'playlist_detected',
                        'playlist_title': playlist_title,
                        'playlist_count': playlist_count
                    })
                    
                    # For now, take the first video
                    # TODO: Implement playlist expansion
                    if info['entries'] and len(info['entries']) > 0:
                        # Find first non-None entry
                        info = next((e for e in info['entries'] if e is not None), None)
                        if info is None:
                            raise ValueError("All playlist entries are unavailable")
                    else:
                        raise ValueError("Playlist is empty")
                
                # Update video metadata
                video.media_type = "video"
                video.title = info.get('title', 'Unknown Title')
                video.platform = info.get('extractor_key', 'Unknown')
                video.thumbnail_url = info.get('thumbnail')
                video.duration = info.get('duration')
                
                # Store raw formats for quality selection
                video.available_formats = info.get('formats', [])
                
                # Estimate filesize from best format
                if video.available_formats:
                    best_format = max(
                        video.available_formats,
                        key=lambda f: f.get('filesize', 0) or f.get('filesize_approx', 0) or 0
                    )
                    video.filesize = best_format.get('filesize') or best_format.get('filesize_approx')
                
                video.status = DownloadStatus.READY
                video.error_message = None
                
                self._send_progress(video.url, {
                    'status': DownloadStatus.READY,
                    'metadata': video.to_dict()
                })
                
        except yt_dlp.utils.DownloadError as e:
            # Fall back to photo extraction for image posts / carousels / direct images
            if self._try_populate_photo_metadata(video, settings):
                return
            error_msg = self._format_download_error(str(e))
            video.status = DownloadStatus.FAILED
            video.error_message = error_msg
            self._send_progress(video.url, {
                'status': DownloadStatus.FAILED,
                'error': error_msg
            })
        
        except Exception as e:
            if self._try_populate_photo_metadata(video, settings):
                return
            error_msg = f"Failed to fetch metadata: {str(e)}"
            video.status = DownloadStatus.FAILED
            video.error_message = error_msg
            self._send_progress(video.url, {
                'status': DownloadStatus.FAILED,
                'error': error_msg
            })

    def _try_populate_photo_metadata(self, video: VideoItem, settings: Dict[str, Any]) -> bool:
        """Attempt to resolve a URL as one or more downloadable photos."""
        photo_info = extract_photo_info(video.url, settings)
        if not photo_info or not photo_info.get('image_urls'):
            return False

        video.media_type = "photo"
        video.image_urls = photo_info['image_urls']
        video.title = photo_info.get('title') or 'Photo'
        video.platform = photo_info.get('platform') or video.platform or 'Image'
        video.thumbnail_url = photo_info.get('thumbnail_url')
        video.filesize = photo_info.get('filesize')
        video.duration = None
        video.available_formats = []
        video.status = DownloadStatus.READY
        video.error_message = None

        self._send_progress(video.url, {
            'status': DownloadStatus.READY,
            'metadata': video.to_dict()
        })
        return True
    
    def _format_download_error(self, error_text: str) -> str:
        """
        Format yt-dlp error messages to be more user-friendly.
        
        Args:
            error_text: Raw error message from yt-dlp
        
        Returns:
            Formatted, user-friendly error message
        """
        error_lower = error_text.lower()
        
        # Common error patterns
        if 'rate-limit reached' in error_lower or 'requested content is not available' in error_lower:
            return (
                "Login required (rate limit). Add browser cookies or a cookies.txt "
                "file in Settings, or update yt-dlp (needs Python 3.11+)."
            )
        
        elif 'private video' in error_lower or 'this video is private' in error_lower:
            return "Video is private. Try using browser cookies in Settings."
        
        elif 'video unavailable' in error_lower or 'video has been removed' in error_lower:
            return "Video is unavailable or has been removed."
        
        elif 'geo' in error_lower and 'restricted' in error_lower:
            return "Video is geo-restricted in your region."
        
        elif 'sign in' in error_lower or 'login' in error_lower:
            return "Sign-in required. Try using browser cookies in Settings."
        
        elif 'age' in error_lower and 'restricted' in error_lower:
            return "Age-restricted video. Try using browser cookies in Settings."
        
        elif 'copyright' in error_lower or 'dmca' in error_lower:
            return "Video removed due to copyright claim."
        
        elif 'no video formats found' in error_lower:
            return "No downloadable video formats found."
        
        elif 'unsupported url' in error_lower:
            return "Unsupported URL or platform."
        
        elif 'http error 404' in error_lower:
            return "Video not found (404 error)."
        
        elif 'http error 403' in error_lower:
            return "Access forbidden (403). The site may be blocking automated downloads."
        
        elif 'connection' in error_lower or 'network' in error_lower:
            return "Network error. Check your internet connection."
        
        elif 'timeout' in error_lower:
            return "Request timed out. Try again later."
        
        # Return original message if no pattern matches, but trim it
        return error_text[:200] if len(error_text) > 200 else error_text
    
    def download_video(self, video: VideoItem, settings: Dict[str, Any]) -> None:
        """
        Download a video using yt-dlp.
        Updates the VideoItem in place and sends progress updates via queue.
        
        Args:
            video: VideoItem to download
            settings: Download settings dictionary
        """
        # Create cancel event for this download
        cancel_event = threading.Event()
        with self._lock:
            self.active_downloads[video.url] = cancel_event
        
        try:
            video.status = DownloadStatus.DOWNLOADING
            video.reset_progress()
            self._send_progress(video.url, {'status': DownloadStatus.DOWNLOADING})
            
            # Photo / multi-photo download branch
            if video.media_type == "photo" and video.image_urls:
                def on_photo_progress(downloaded: int, total: int, speed: Optional[float]) -> None:
                    video.downloaded_bytes = downloaded
                    video.total_bytes = total
                    video.progress_percent = (downloaded / total * 100.0) if total > 0 else 0.0
                    video.download_speed = speed
                    now = time.monotonic()
                    last_emit = self._last_progress_emit.get(video.url, 0.0)
                    if now - last_emit >= 0.1:
                        self._last_progress_emit[video.url] = now
                        self._send_progress(video.url, {
                            'status': DownloadStatus.DOWNLOADING,
                            'progress': video.progress_percent,
                            'speed': speed,
                            'downloaded': downloaded,
                            'total': total,
                        })

                saved_paths = download_photos(
                    image_urls=video.image_urls,
                    title=video.title or 'photo',
                    download_folder=settings['download_folder'],
                    progress_callback=on_photo_progress,
                    cancel_event=cancel_event,
                )
                video.output_path = saved_paths[0]
                video.status = DownloadStatus.COMPLETED
                video.progress_percent = 100.0
                msg = f"{len(saved_paths)} photos saved" if len(saved_paths) > 1 else ""
                self._send_progress(video.url, {
                    'status': DownloadStatus.COMPLETED,
                    'output_path': video.output_path,
                    'message': msg,
                })
                return

            # Prepare output template
            output_template = os.path.join(
                settings['download_folder'],
                settings['filename_template']
            )
            
            # Build yt-dlp options
            ydl_opts = {
                'outtmpl': output_template,
                'quiet': True,
                'no_warnings': True,
                'concurrent_fragment_downloads': 4,
                'retries': 5,
                'fragment_retries': 5,
                'socket_timeout': 30,
                'progress_hooks': [lambda d: self._progress_hook(d, video, cancel_event)],
            }
            
            # Format selection
            if video.selected_quality:
                ydl_opts['format'] = video.selected_quality
            else:
                ydl_opts['format'] = 'bestvideo+bestaudio/best'
            
            # Merge output format
            if settings['output_format'] in ['mp4', 'mkv', 'webm']:
                ydl_opts['merge_output_format'] = settings['output_format']
            elif settings['output_format'] == 'mp3':
                ydl_opts['format'] = 'bestaudio/best'
                ydl_opts['postprocessors'] = [{
                    'key': 'FFmpegExtractAudio',
                    'preferredcodec': 'mp3',
                    'preferredquality': '192',
                }]
            
            apply_cookie_options(ydl_opts, settings)
            
            # Additional options
            if settings.get('download_subtitles'):
                ydl_opts['writesubtitles'] = True
                ydl_opts['writeautomaticsub'] = True
            
            if settings.get('download_thumbnails'):
                ydl_opts['writethumbnail'] = True
            
            if settings.get('embed_metadata'):
                ydl_opts['embed_metadata'] = True
            
            # Download
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(video.url, download=True)
                
                # Get output filename
                if 'requested_downloads' in info and info['requested_downloads']:
                    video.output_path = info['requested_downloads'][0].get('filepath')
                else:
                    video.output_path = ydl.prepare_filename(info)
            
            # Check if cancelled during download
            if cancel_event.is_set():
                video.status = DownloadStatus.CANCELLED
                self._send_progress(video.url, {'status': DownloadStatus.CANCELLED})
            else:
                video.status = DownloadStatus.COMPLETED
                video.progress_percent = 100.0
                self._send_progress(video.url, {
                    'status': DownloadStatus.COMPLETED,
                    'output_path': video.output_path
                })
        
        except yt_dlp.utils.DownloadError as e:
            if cancel_event.is_set():
                video.status = DownloadStatus.CANCELLED
                self._send_progress(video.url, {'status': DownloadStatus.CANCELLED})
            else:
                # Check if it's an authentication error for Instagram/TikTok
                error_str = str(e).lower()
                if ('login' in error_str or 'private' in error_str or 'sign in' in error_str
                        or 'rate-limit' in error_str) and \
                   video.platform in ['Instagram', 'TikTok']:
                    # Try platform-specific downloader as fallback
                    if self._try_platform_fallback(video, settings):
                        return  # Success via fallback
                
                # Normal error handling
                self._handle_download_failure(video, str(e))
        
        except Exception as e:
            if cancel_event.is_set():
                video.status = DownloadStatus.CANCELLED
                self._send_progress(video.url, {'status': DownloadStatus.CANCELLED})
            else:
                self._handle_download_failure(video, str(e))
        
        finally:
            # Remove from active downloads
            with self._lock:
                self.active_downloads.pop(video.url, None)
            self._last_progress_emit.pop(video.url, None)
    
    def _handle_download_failure(self, video: VideoItem, error_text: str) -> None:
        """
        Handle download failure with retry logic.
        
        Args:
            video: VideoItem that failed
            error_text: Error message from exception
        """
        # Format the error message
        error_msg = self._format_download_error(error_text)
        
        # Check if we can retry
        if video.can_retry():
            video.retry_count += 1
            video.error_message = f"{error_msg} (Retry {video.retry_count}/{video.max_retries})"
            video.status = DownloadStatus.FAILED
            
            # Send retry notification
            self._send_progress(video.url, {
                'status': DownloadStatus.FAILED,
                'error': video.error_message,
                'can_retry': True,
                'retry_count': video.retry_count
            })
        else:
            # Max retries reached
            video.status = DownloadStatus.FAILED
            video.error_message = f"{error_msg} (Max retries reached)"
            
            self._send_progress(video.url, {
                'status': DownloadStatus.FAILED,
                'error': video.error_message,
                'can_retry': False
            })
    
    def _try_platform_fallback(self, video: VideoItem, settings: Dict[str, Any]) -> bool:
        """
        Try platform-specific downloader as fallback.
        
        Args:
            video: VideoItem to download
            settings: Download settings
        
        Returns:
            True if successful, False otherwise
        """
        try:
            # Send status update
            self._send_progress(video.url, {
                'status': 'fallback_download',
                'message': f'Trying alternative {video.platform} downloader...'
            })
            
            # Prepare output path
            from utils import sanitize_filename
            filename = sanitize_filename(video.title or 'video') + '.mp4'
            output_path = os.path.join(settings['download_folder'], filename)
            
            # Try platform-specific download
            success = try_platform_specific_download(
                video.url,
                video.platform,
                output_path
            )
            
            if success:
                video.output_path = output_path
                video.status = DownloadStatus.COMPLETED
                video.progress_percent = 100.0
                
                self._send_progress(video.url, {
                    'status': DownloadStatus.COMPLETED,
                    'output_path': output_path,
                    'message': f'Downloaded via alternative {video.platform} downloader'
                })
                return True
            
            return False
        
        except Exception as e:
            print(f"Platform fallback failed: {e}")
            return False
    
    def cancel_download(self, url: str) -> None:
        """
        Cancel an active download.
        
        Args:
            url: URL of the video to cancel
        """
        with self._lock:
            if url in self.active_downloads:
                self.active_downloads[url].set()
    
    def _progress_hook(self, data: Dict[str, Any], video: VideoItem, cancel_event: threading.Event) -> None:
        """
        yt-dlp progress hook callback.
        
        Args:
            data: Progress data from yt-dlp
            video: VideoItem being downloaded
            cancel_event: Event to check for cancellation
        """
        # Check for cancellation
        if cancel_event.is_set():
            raise yt_dlp.utils.DownloadError("Download cancelled by user")
        
        status = data.get('status')
        
        if status == 'downloading':
            video.downloaded_bytes = data.get('downloaded_bytes', 0)
            video.total_bytes = data.get('total_bytes') or data.get('total_bytes_estimate', 0)
            
            if video.total_bytes > 0:
                video.progress_percent = (video.downloaded_bytes / video.total_bytes) * 100
            
            video.download_speed = data.get('speed')
            video.eta = data.get('eta')
            
            now = time.monotonic()
            last_emit = self._last_progress_emit.get(video.url, 0.0)
            if now - last_emit >= 0.1:
                self._last_progress_emit[video.url] = now
                self._send_progress(video.url, {
                    'status': DownloadStatus.DOWNLOADING,
                    'progress': video.progress_percent,
                    'speed': video.download_speed,
                    'eta': video.eta,
                    'downloaded': video.downloaded_bytes,
                    'total': video.total_bytes,
                })
        
        elif status == 'finished':
            video.status = DownloadStatus.MERGING
            video.progress_percent = 100.0
            self._send_progress(video.url, {
                'status': DownloadStatus.MERGING,
                'progress': 100.0
            })
    
    def _send_progress(self, url: str, data: Dict[str, Any]) -> None:
        """
        Send progress update to the queue.
        
        Args:
            url: Video URL
            data: Progress data dictionary
        """
        data['url'] = url
        self.progress_queue.put(data)


def get_available_qualities(formats: List[Dict[str, Any]]) -> List[QualityOption]:
    """
    Extract and format available quality options from yt-dlp formats.
    
    Args:
        formats: List of format dictionaries from yt-dlp
    
    Returns:
        List of QualityOption objects, sorted by quality (best first)
    """
    if not formats:
        return [QualityOption(label="Best available", format_id="best")]
    
    quality_map: Dict[str, QualityOption] = {}
    
    for fmt in formats:
        # Skip audio-only formats
        if fmt.get('vcodec') == 'none':
            continue
        
        height = fmt.get('height')
        if not height:
            continue
        
        # Create quality label
        resolution = f"{height}p"
        ext = fmt.get('ext', 'mp4')
        filesize = fmt.get('filesize') or fmt.get('filesize_approx')
        
        # Create format selector that prefers combined formats
        format_id = f"bestvideo[height<={height}]+bestaudio/best[height<={height}]"
        
        label = f"{resolution} ({ext})"
        if filesize:
            label += f" - {format_bytes(filesize)}"
        
        # Use height as key to avoid duplicates
        if resolution not in quality_map:
            quality_map[resolution] = QualityOption(
                label=label,
                format_id=format_id,
                resolution=f"{fmt.get('width', '?')}x{height}",
                filesize=filesize,
                codec=fmt.get('vcodec')
            )
    
    # Sort by height (descending)
    qualities = list(quality_map.values())
    qualities.sort(key=lambda q: int(q.resolution.split('x')[-1]), reverse=True)
    
    # Add "best available" option at the top
    qualities.insert(0, QualityOption(
        label="Best available",
        format_id="bestvideo+bestaudio/best"
    ))
    
    return qualities


def find_closest_quality(available_qualities: List[QualityOption], target_quality: str) -> QualityOption:
    """
    Find the closest available quality to the target.
    
    Args:
        available_qualities: List of available quality options
        target_quality: Target quality (e.g., "1080p")
    
    Returns:
        Closest matching QualityOption
    """
    if not available_qualities:
        return QualityOption(label="Best available", format_id="best")
    
    # Extract target height
    try:
        target_height = int(target_quality.rstrip('p'))
    except (ValueError, AttributeError):
        return available_qualities[0]  # Return best if can't parse
    
    # Find closest match
    best_match = available_qualities[0]
    min_diff = float('inf')
    
    for quality in available_qualities:
        if quality.resolution:
            try:
                height = int(quality.resolution.split('x')[-1])
                diff = abs(height - target_height)
                if diff < min_diff:
                    min_diff = diff
                    best_match = quality
            except (ValueError, IndexError):
                continue
    
    return best_match
