"""
Data models for MultiGrab video downloader.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional, Dict, Any, List


class DownloadStatus(Enum):
    """Status of a video download operation."""
    PENDING = "pending"
    FETCHING = "fetching"
    READY = "ready"
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    MERGING = "merging"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class VideoItem:
    """Represents a video to be downloaded."""
    url: str
    status: DownloadStatus = DownloadStatus.PENDING
    
    # Metadata fields (populated after fetching)
    title: Optional[str] = None
    platform: Optional[str] = None
    thumbnail_url: Optional[str] = None
    duration: Optional[int] = None  # seconds
    filesize: Optional[int] = None  # bytes
    
    # Available formats (populated after fetching)
    available_formats: List[Dict[str, Any]] = field(default_factory=list)
    selected_quality: Optional[str] = None  # yt-dlp format selector string
    
    # Download progress
    progress_percent: float = 0.0
    download_speed: Optional[str] = None
    eta: Optional[str] = None
    downloaded_bytes: int = 0
    total_bytes: int = 0
    
    # Output
    output_path: Optional[str] = None
    
    # Error handling
    error_message: Optional[str] = None
    retry_count: int = 0
    max_retries: int = 3
    
    # Media type & photo support
    media_type: str = "video"  # "video" or "photo"
    image_urls: List[str] = field(default_factory=list)  # Direct image URLs for photos/carousels

    # UI state
    include: bool = True  # Whether to download this video
    download_requested: bool = False  # Queued to download once metadata is ready
    
    def __post_init__(self):
        """Validate and normalize data after initialization."""
        if isinstance(self.status, str):
            self.status = DownloadStatus(self.status)
    
    def can_retry(self) -> bool:
        """Check if this video can be retried after failure."""
        return self.retry_count < self.max_retries
    
    def reset_progress(self) -> None:
        """Reset download progress counters."""
        self.progress_percent = 0.0
        self.download_speed = None
        self.eta = None
        self.downloaded_bytes = 0
        self.total_bytes = 0
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert to dictionary for serialization."""
        return {
            'url': self.url,
            'status': self.status.value,
            'title': self.title,
            'platform': self.platform,
            'thumbnail_url': self.thumbnail_url,
            'duration': self.duration,
            'filesize': self.filesize,
            'selected_quality': self.selected_quality,
            'progress_percent': self.progress_percent,
            'output_path': self.output_path,
            'error_message': self.error_message,
            'retry_count': self.retry_count,
            'include': self.include,
        }
