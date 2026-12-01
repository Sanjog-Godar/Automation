"""
Configuration management for MultiGrab.
Handles settings persistence to JSON file.
"""
import json
import os
from pathlib import Path
from typing import Optional, Dict, Any
from dataclasses import dataclass, asdict


@dataclass
class Settings:
    """Application settings with persistence."""
    
    # Download settings
    download_folder: str = ""
    output_format: str = "mp4"  # mp4, mkv, webm, mp3
    filename_template: str = "%(title)s.%(ext)s"
    
    # Quality settings
    prefer_quality: str = "1080p"  # Default quality preference
    
    # Cookies (needed for Instagram and other sites that require a login)
    cookies_from_browser: Optional[str] = None  # chrome, firefox, edge, etc.
    cookies_file: Optional[str] = None  # path to an exported cookies.txt (Netscape format)
    
    # Additional options
    download_subtitles: bool = False
    download_thumbnails: bool = False
    embed_metadata: bool = True
    
    # Performance
    simultaneous_downloads: int = 3
    
    # UI settings
    theme: str = "dark"  # dark, light, system
    window_width: int = 1200
    window_height: int = 800
    window_x: Optional[int] = None
    window_y: Optional[int] = None
    
    def __post_init__(self):
        """Initialize default download folder if not set."""
        if not self.download_folder:
            self.download_folder = str(Path.home() / "Downloads" / "MultiGrab")
    
    @classmethod
    def get_config_path(cls) -> Path:
        """Get the path to the configuration file."""
        config_dir = Path.home() / ".multigrab"
        config_dir.mkdir(exist_ok=True)
        return config_dir / "settings.json"
    
    @classmethod
    def load(cls) -> 'Settings':
        """Load settings from JSON file or return defaults."""
        config_path = cls.get_config_path()
        
        if config_path.exists():
            try:
                with open(config_path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    return cls(**data)
            except (json.JSONDecodeError, TypeError, ValueError) as e:
                print(f"Error loading settings: {e}. Using defaults.")
                return cls()
        
        return cls()
    
    def save(self) -> None:
        """Save settings to JSON file."""
        config_path = self.get_config_path()
        
        try:
            with open(config_path, 'w', encoding='utf-8') as f:
                json.dump(asdict(self), f, indent=2)
        except Exception as e:
            print(f"Error saving settings: {e}")
    
    def ensure_download_folder_exists(self) -> None:
        """Create the download folder if it doesn't exist."""
        Path(self.download_folder).mkdir(parents=True, exist_ok=True)
    
    def to_dict(self) -> Dict[str, Any]:
        """Convert settings to dictionary."""
        return asdict(self)
