"""
GUI components for MultiGrab using CustomTkinter.
"""
import customtkinter as ctk
from typing import List, Callable, Optional, Dict
from pathlib import Path
import threading
import io
from PIL import Image
import requests

from models import VideoItem, DownloadStatus
from config import Settings
from utils import (
    parse_urls, deduplicate_urls, is_valid_url, 
    format_bytes, format_duration, check_ffmpeg_installed
)


class VideoRowWidget(ctk.CTkFrame):
    """Individual video row with thumbnail, metadata, and controls."""
    
    def __init__(self, parent, video: VideoItem, on_remove: Callable = None, on_retry: Callable = None):
        super().__init__(parent, fg_color="gray20", corner_radius=8)
        
        self.video = video
        self.on_remove = on_remove
        self.on_retry = on_retry
        self.thumbnail_image = None
        self._spinner_animation_id = None
        self._spinner_index = 0
        self._spinner_frames = ["◐", "◓", "◑", "◒"]
        
        # Configure grid
        self.grid_columnconfigure(2, weight=1)
        
        # Row 1: Checkbox, Thumbnail, Info, Remove button
        self._create_main_row()
        
        # Row 2: Progress bar (initially hidden)
        self.progress_bar = ctk.CTkProgressBar(self, height=8)
        self.progress_bar.grid(row=1, column=0, columnspan=4, padx=10, pady=(0, 5), sticky="ew")
        self.progress_bar.set(0)
        self.progress_bar.grid_remove()  # Hide initially
        
        # Row 3: Status label (initially hidden)
        self.status_label = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(size=11),
            text_color="gray"
        )
        self.status_label.grid(row=2, column=0, columnspan=4, padx=10, pady=(0, 5), sticky="w")
        self.status_label.grid_remove()  # Hide initially
    
    def _create_main_row(self):
        """Create the main row with checkbox, thumbnail, info, and controls."""
        # Checkbox (column 0)
        self.include_checkbox = ctk.CTkCheckBox(
            self,
            text="",
            width=30,
            command=self._on_checkbox_changed
        )
        self.include_checkbox.grid(row=0, column=0, padx=(10, 5), pady=10, sticky="w")
        if self.video.include:
            self.include_checkbox.select()
        
        # Thumbnail placeholder (column 1)
        self.thumbnail_label = ctk.CTkLabel(
            self,
            text="📹",
            width=80,
            height=60,
            fg_color="gray30",
            corner_radius=6,
            font=ctk.CTkFont(size=32)
        )
        self.thumbnail_label.grid(row=0, column=1, padx=5, pady=10, sticky="w")
        
        # Info frame (column 2)
        info_frame = ctk.CTkFrame(self, fg_color="transparent")
        info_frame.grid(row=0, column=2, padx=10, pady=10, sticky="ew")
        info_frame.grid_columnconfigure(0, weight=1)
        
        # Title
        self.title_label = ctk.CTkLabel(
            info_frame,
            text=self.video.title or self.video.url,
            font=ctk.CTkFont(size=14, weight="bold"),
            anchor="w",
            justify="left"
        )
        self.title_label.grid(row=0, column=0, sticky="ew")
        
        # Metadata row
        metadata_text = self._format_metadata()
        self.metadata_label = ctk.CTkLabel(
            info_frame,
            text=metadata_text,
            font=ctk.CTkFont(size=11),
            text_color="gray",
            anchor="w"
        )
        self.metadata_label.grid(row=1, column=0, sticky="w", pady=(2, 0))
        
        # Quality selector (initially hidden, shown when ready)
        self.quality_frame = ctk.CTkFrame(info_frame, fg_color="transparent")
        self.quality_frame.grid(row=2, column=0, sticky="w", pady=(5, 0))
        
        ctk.CTkLabel(
            self.quality_frame,
            text="Quality:",
            font=ctk.CTkFont(size=11)
        ).pack(side="left", padx=(0, 5))
        
        self.quality_combo = ctk.CTkComboBox(
            self.quality_frame,
            values=["Best available"],
            width=200,
            state="disabled",
            command=self._on_quality_changed
        )
        self.quality_combo.set("Best available")
        self.quality_combo.pack(side="left")
        
        self.quality_frame.grid_remove()  # Hide until ready
        
        # Store quality option objects (set by controller)
        self.quality_option_objects = []
        
        # Remove button (column 3)
        self.remove_button = ctk.CTkButton(
            self,
            text="✕",
            width=30,
            height=30,
            fg_color="red",
            hover_color="darkred",
            command=self._on_remove_clicked,
            font=ctk.CTkFont(size=16, weight="bold")
        )
        self.remove_button.grid(row=0, column=3, padx=10, pady=10, sticky="ne")
    
    def _format_metadata(self) -> str:
        """Format metadata string for display."""
        parts = []
        
        if self.video.media_type == "photo":
            count = len(self.video.image_urls)
            photo_label = f"📷 {count} Photos" if count > 1 else "📷 Photo"
            parts.append(photo_label)
        
        if self.video.platform:
            parts.append(f"📺 {self.video.platform}")
        
        if self.video.duration:
            parts.append(f"⏱ {format_duration(self.video.duration)}")
        
        if self.video.filesize:
            parts.append(f"💾 {format_bytes(self.video.filesize)}")
        
        return " • ".join(parts) if parts else "Fetching metadata..."
    
    def _on_checkbox_changed(self):
        """Handle checkbox state change."""
        self.video.include = self.include_checkbox.get() == 1
    
    def _on_remove_clicked(self):
        """Handle remove button click."""
        if self.on_remove:
            self.on_remove(self.video)
    
    def update_display(self):
        """Update the display with current video data."""
        # Update title
        self.title_label.configure(text=self.video.title or self.video.url)
        
        # Update metadata
        self.metadata_label.configure(text=self._format_metadata())
        
        # Update status display based on video status
        if self.video.status == DownloadStatus.FETCHING:
            self.status_label.configure(text="🔄 Fetching metadata...", text_color="blue")
            self.status_label.grid()
            self._start_spinner()
        
        elif self.video.status == DownloadStatus.READY:
            self._stop_spinner()
            self.status_label.configure(text="✓ Ready to download", text_color="green")
            self.status_label.grid()
            if self.video.media_type != "photo":
                self.quality_frame.grid()  # Show quality selector for videos
            else:
                self.quality_frame.grid_remove()
            
            # Load thumbnail if available
            if self.video.thumbnail_url and not self.thumbnail_image:
                threading.Thread(
                    target=self._load_thumbnail,
                    args=(self.video.thumbnail_url,),
                    daemon=True
                ).start()
        
        elif self.video.status == DownloadStatus.QUEUED:
            self._stop_spinner()
            self.status_label.configure(text="⏳ Queued...", text_color="orange")
            self.status_label.grid()
        
        elif self.video.status == DownloadStatus.DOWNLOADING:
            self._stop_spinner()
            
            # Format progress text with speed and ETA
            progress_text = f"⬇ Downloading... {self.video.progress_percent:.1f}%"
            
            if self.video.download_speed:
                from utils import format_speed
                speed_str = format_speed(self.video.download_speed)
                progress_text += f" • {speed_str}"
            
            if self.video.eta:
                from utils import format_eta
                eta_str = format_eta(self.video.eta)
                progress_text += f" • ETA: {eta_str}"
            
            self.status_label.configure(text=progress_text, text_color="blue")
            self.status_label.grid()
            self.progress_bar.grid()
            self.progress_bar.set(self.video.progress_percent / 100)
        
        elif self.video.status == DownloadStatus.MERGING:
            self._stop_spinner()
            self.status_label.configure(text="🔧 Merging video+audio...", text_color="blue")
            self.status_label.grid()
            self.progress_bar.grid()
            self.progress_bar.set(1.0)
        
        elif self.video.status == DownloadStatus.COMPLETED:
            self._stop_spinner()
            self.status_label.configure(text="✓ Download complete", text_color="green")
            self.status_label.grid()
            self.progress_bar.grid()
            self.progress_bar.set(1.0)
            
            # Show "Open Folder" button
            if self.video.output_path:
                self._show_open_folder_button()
        
        elif self.video.status == DownloadStatus.FAILED:
            self._stop_spinner()
            error_text = f"✗ Failed: {self.video.error_message or 'Unknown error'}"
            self.status_label.configure(text=error_text, text_color="red")
            self.status_label.grid()
            
            # Show retry option if can retry
            if self.video.can_retry():
                self._show_retry_button()
        
        elif self.video.status == DownloadStatus.CANCELLED:
            self._stop_spinner()
            self.status_label.configure(text="⊗ Cancelled", text_color="gray")
            self.status_label.grid()
    
    def _show_retry_button(self):
        """Show retry button for failed videos."""
        # Check if retry button already exists
        if hasattr(self, 'retry_button') and self.retry_button.winfo_exists():
            return
        
        # Create retry button
        self.retry_button = ctk.CTkButton(
            self,
            text="↻ Retry",
            width=80,
            height=25,
            fg_color="orange",
            hover_color="darkorange",
            command=self._on_retry_clicked,
            font=ctk.CTkFont(size=11)
        )
        self.retry_button.grid(row=2, column=3, padx=10, pady=(0, 5), sticky="e")
    
    def _hide_retry_button(self):
        """Hide retry button."""
        if hasattr(self, 'retry_button') and self.retry_button.winfo_exists():
            self.retry_button.destroy()
    
    def _on_retry_clicked(self):
        """Handle retry button click."""
        # Hide retry button
        self._hide_retry_button()
        
        # Reset video state for retry
        self.video.status = DownloadStatus.PENDING
        self.video.error_message = None
        self.video.retry_count += 1
        
        # Trigger re-fetch (the app controller should handle this)
        # We'll add a callback for this
        if hasattr(self, 'on_retry') and self.on_retry:
            self.on_retry(self.video)
    
    def _show_open_folder_button(self):
        """Show open folder button for completed videos."""
        # Check if button already exists
        if hasattr(self, 'open_folder_button') and self.open_folder_button.winfo_exists():
            return
        
        # Create open folder button
        self.open_folder_button = ctk.CTkButton(
            self,
            text="📁 Open Folder",
            width=120,
            height=25,
            fg_color="green",
            hover_color="darkgreen",
            command=self._on_open_folder_clicked,
            font=ctk.CTkFont(size=11)
        )
        self.open_folder_button.grid(row=2, column=3, padx=10, pady=(0, 5), sticky="e")
    
    def _on_open_folder_clicked(self):
        """Handle open folder button click."""
        if self.video.output_path:
            import os
            import subprocess
            import platform
            
            folder_path = os.path.dirname(self.video.output_path)
            
            try:
                # Open folder in file explorer
                if platform.system() == 'Windows':
                    os.startfile(folder_path)
                elif platform.system() == 'Darwin':  # macOS
                    subprocess.run(['open', folder_path])
                else:  # Linux
                    subprocess.run(['xdg-open', folder_path])
            except Exception as e:
                print(f"Failed to open folder: {e}")
    
    def _start_spinner(self):
        """Start the spinner animation."""
        if self._spinner_animation_id is None:
            self._animate_spinner()
    
    def _stop_spinner(self):
        """Stop the spinner animation."""
        if self._spinner_animation_id is not None:
            self.after_cancel(self._spinner_animation_id)
            self._spinner_animation_id = None
            self._spinner_index = 0
    
    def _animate_spinner(self):
        """Animate the spinner icon."""
        if self.video.status == DownloadStatus.FETCHING:
            # Update spinner icon
            spinner_char = self._spinner_frames[self._spinner_index]
            self.status_label.configure(text=f"{spinner_char} Fetching metadata...")
            
            # Advance to next frame
            self._spinner_index = (self._spinner_index + 1) % len(self._spinner_frames)
            
            # Schedule next frame
            self._spinner_animation_id = self.after(150, self._animate_spinner)
        else:
            self._stop_spinner()
    
    def _load_thumbnail(self, url: str):
        """Load thumbnail image from URL in background thread."""
        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()
            
            # Load image
            image_data = io.BytesIO(response.content)
            pil_image = Image.open(image_data)
            
            # Resize to fit
            pil_image.thumbnail((80, 60), Image.Resampling.LANCZOS)
            
            # Convert to CTkImage
            self.thumbnail_image = ctk.CTkImage(
                light_image=pil_image,
                dark_image=pil_image,
                size=(80, 60)
            )
            
            # Update UI on main thread
            self.after(0, lambda: self.thumbnail_label.configure(
                image=self.thumbnail_image,
                text=""
            ))
        
        except Exception as e:
            print(f"Failed to load thumbnail: {e}")
    
    def set_quality_options(self, options: List[str]):
        """Set available quality options."""
        if options:
            self.quality_combo.configure(values=options, state="normal")
            # Set to first option (usually "Best available")
            if options:
                self.quality_combo.set(options[0])
    
    def get_selected_quality(self) -> str:
        """Get the currently selected quality."""
        return self.quality_combo.get()
    
    def _on_quality_changed(self, selected_label: str):
        """Handle quality selection change."""
        # Find the corresponding QualityOption
        if self.quality_option_objects:
            for quality_opt in self.quality_option_objects:
                if quality_opt.label == selected_label:
                    self.video.selected_quality = quality_opt.format_id
                    break


class MultiGrabApp(ctk.CTk):
    """Main application window."""
    
    def __init__(self):
        super().__init__()
        
        # Load settings
        self.settings = Settings.load()
        
        # Window configuration
        self.title("MultiGrab - Multi-Platform Video Downloader")
        self.geometry(f"{self.settings.window_width}x{self.settings.window_height}")
        
        # Set theme
        ctk.set_appearance_mode(self.settings.theme)
        ctk.set_default_color_theme("blue")
        
        # Data
        self.videos: List[VideoItem] = []
        self.video_widgets: Dict[str, VideoRowWidget] = {}  # url -> widget mapping
        
        # Callbacks (set by main.py)
        self.on_add_links: Optional[Callable[[List[str]], None]] = None
        self.on_start_downloads: Optional[Callable[[], None]] = None
        self.on_cancel_all: Optional[Callable[[], None]] = None
        self.on_settings_changed: Optional[Callable[[Settings], None]] = None
        self.on_retry_video: Optional[Callable[[VideoItem], None]] = None
        
        # Build UI
        self._create_widgets()
        
        # Check FFmpeg
        self._check_ffmpeg()
        
        # Restore window position
        if self.settings.window_x is not None and self.settings.window_y is not None:
            self.geometry(f"+{self.settings.window_x}+{self.settings.window_y}")
        
        # Bind window close event
        self.protocol("WM_DELETE_WINDOW", self._on_closing)
    
    def _create_widgets(self):
        """Create all GUI widgets."""
        # Configure grid
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        
        # Header Frame
        self._create_header()
        
        # Input Frame
        self._create_input_frame()
        
        # Video List Frame
        self._create_video_list_frame()
        
        # Controls Frame
        self._create_controls_frame()
        
        # Status Bar
        self._create_status_bar()
    
    def _create_header(self):
        """Create header with title and theme toggle."""
        header_frame = ctk.CTkFrame(self, fg_color="transparent")
        header_frame.grid(row=0, column=0, padx=10, pady=(10, 0), sticky="ew")
        header_frame.grid_columnconfigure(1, weight=1)
        
        # Title
        title_label = ctk.CTkLabel(
            header_frame,
            text="🎬 MultiGrab",
            font=ctk.CTkFont(size=24, weight="bold")
        )
        title_label.grid(row=0, column=0, padx=10, pady=5, sticky="w")
        
        # Theme toggle
        theme_frame = ctk.CTkFrame(header_frame, fg_color="transparent")
        theme_frame.grid(row=0, column=2, padx=10, pady=5, sticky="e")
        
        ctk.CTkLabel(theme_frame, text="Theme:").pack(side="left", padx=(0, 5))
        
        self.theme_toggle = ctk.CTkSegmentedButton(
            theme_frame,
            values=["System", "Dark", "Light"],
            command=self._on_theme_changed
        )
        self.theme_toggle.set(self.settings.theme.capitalize())
        self.theme_toggle.pack(side="left")
    
    def _create_input_frame(self):
        """Create URL input frame."""
        input_frame = ctk.CTkFrame(self)
        input_frame.grid(row=1, column=0, padx=10, pady=10, sticky="ew")
        input_frame.grid_columnconfigure(0, weight=1)
        
        # Label
        label = ctk.CTkLabel(
            input_frame,
            text="Paste video or photo links (one per line, or separated by commas/spaces):",
            font=ctk.CTkFont(size=12)
        )
        label.grid(row=0, column=0, padx=10, pady=(10, 5), sticky="w")
        
        # Text input
        self.url_input = ctk.CTkTextbox(input_frame, height=100)
        self.url_input.grid(row=1, column=0, columnspan=3, padx=10, pady=5, sticky="ew")
        
        # Buttons
        button_frame = ctk.CTkFrame(input_frame, fg_color="transparent")
        button_frame.grid(row=2, column=0, columnspan=3, padx=10, pady=(5, 10), sticky="ew")
        
        self.add_button = ctk.CTkButton(
            button_frame,
            text="Add Links",
            command=self._on_add_links_clicked,
            width=120
        )
        self.add_button.pack(side="left", padx=(0, 5))
        
        self.clear_input_button = ctk.CTkButton(
            button_frame,
            text="Clear Input",
            command=lambda: self.url_input.delete("1.0", "end"),
            width=120,
            fg_color="gray",
            hover_color="darkgray"
        )
        self.clear_input_button.pack(side="left", padx=5)
        
        self.settings_button = ctk.CTkButton(
            button_frame,
            text="⚙ Settings",
            command=self._open_settings,
            width=120
        )
        self.settings_button.pack(side="right")
        
        # About button
        self.about_button = ctk.CTkButton(
            button_frame,
            text="ℹ About",
            command=self._open_about,
            width=120
        )
        self.about_button.pack(side="right", padx=(0, 5))
    
    def _create_video_list_frame(self):
        """Create scrollable video list frame."""
        list_frame = ctk.CTkFrame(self)
        list_frame.grid(row=2, column=0, padx=10, pady=(0, 10), sticky="nsew")
        list_frame.grid_columnconfigure(0, weight=1)
        list_frame.grid_rowconfigure(0, weight=1)
        
        # Scrollable frame for video items
        self.video_list_scroll = ctk.CTkScrollableFrame(
            list_frame,
            label_text="Videos (0)"
        )
        self.video_list_scroll.grid(row=0, column=0, padx=5, pady=5, sticky="nsew")
        self.video_list_scroll.grid_columnconfigure(0, weight=1)
        
        # Placeholder label
        self.placeholder_label = ctk.CTkLabel(
            self.video_list_scroll,
            text="No videos added yet. Paste links above and click 'Add Links'.",
            font=ctk.CTkFont(size=14),
            text_color="gray"
        )
        self.placeholder_label.grid(row=0, column=0, pady=50)
    
    def _create_controls_frame(self):
        """Create download controls frame."""
        controls_frame = ctk.CTkFrame(self)
        controls_frame.grid(row=3, column=0, padx=10, pady=(0, 10), sticky="ew")
        controls_frame.grid_columnconfigure(2, weight=1)
        
        # Left side buttons
        left_buttons = ctk.CTkFrame(controls_frame, fg_color="transparent")
        left_buttons.grid(row=0, column=0, sticky="w")
        
        # Download button
        self.download_button = ctk.CTkButton(
            left_buttons,
            text="Download All",
            command=self._on_download_clicked,
            width=150,
            height=40,
            font=ctk.CTkFont(size=14, weight="bold"),
            state="disabled"
        )
        self.download_button.pack(side="left", padx=(10, 5))
        
        # Apply to All button
        self.apply_quality_button = ctk.CTkButton(
            left_buttons,
            text="Apply Quality to All",
            command=self._on_apply_quality_clicked,
            width=150,
            height=40,
            fg_color="gray40",
            hover_color="gray50",
            state="disabled"
        )
        self.apply_quality_button.pack(side="left", padx=5)
        
        # Open Downloads Folder button
        self.open_downloads_button = ctk.CTkButton(
            left_buttons,
            text="📁 Open Downloads",
            command=self._on_open_downloads_clicked,
            width=150,
            height=40,
            fg_color="gray40",
            hover_color="gray50"
        )
        self.open_downloads_button.pack(side="left", padx=5)
        
        # Overall progress bar (center)
        self.overall_progress = ctk.CTkProgressBar(controls_frame)
        self.overall_progress.grid(row=0, column=2, padx=10, pady=10, sticky="ew")
        self.overall_progress.set(0)
        
        # Cancel button (right)
        self.cancel_button = ctk.CTkButton(
            controls_frame,
            text="Cancel All",
            command=self._on_cancel_clicked,
            width=150,
            height=40,
            fg_color="red",
            hover_color="darkred",
            state="disabled"
        )
        self.cancel_button.grid(row=0, column=3, padx=10, pady=10, sticky="e")
    
    def _create_status_bar(self):
        """Create status bar at bottom."""
        status_frame = ctk.CTkFrame(self, height=30)
        status_frame.grid(row=4, column=0, padx=0, pady=0, sticky="ew")
        status_frame.grid_columnconfigure(0, weight=1)
        
        self.status_label = ctk.CTkLabel(
            status_frame,
            text="Ready",
            font=ctk.CTkFont(size=11),
            anchor="w"
        )
        self.status_label.grid(row=0, column=0, padx=10, pady=5, sticky="w")
        
        self.ffmpeg_label = ctk.CTkLabel(
            status_frame,
            text="",
            font=ctk.CTkFont(size=11),
            anchor="e"
        )
        self.ffmpeg_label.grid(row=0, column=1, padx=10, pady=5, sticky="e")
    
    def _check_ffmpeg(self):
        """Check if FFmpeg is installed and update status."""
        is_installed, path = check_ffmpeg_installed()
        
        if is_installed:
            self.ffmpeg_label.configure(
                text="✓ FFmpeg detected",
                text_color="green"
            )
        else:
            self.ffmpeg_label.configure(
                text="⚠ FFmpeg not found (required for merging video+audio)",
                text_color="orange"
            )
    
    def _on_theme_changed(self, value: str):
        """Handle theme change."""
        theme = value.lower()
        ctk.set_appearance_mode(theme)
        self.settings.theme = theme
        self.settings.save()
    
    def _on_add_links_clicked(self):
        """Handle add links button click."""
        text = self.url_input.get("1.0", "end").strip()
        
        if not text:
            self.show_status("Please paste some video links first", error=True)
            return
        
        # Parse URLs
        urls = parse_urls(text)
        urls = deduplicate_urls(urls)
        
        if not urls:
            self.show_status("No valid URLs found", error=True)
            return
        
        # Clear input
        self.url_input.delete("1.0", "end")
        
        # Callback to main
        if self.on_add_links:
            self.on_add_links(urls)
        
        self.show_status(f"Added {len(urls)} video(s)")
    
    def _on_download_clicked(self):
        """Handle download button click."""
        if self.on_start_downloads:
            self.on_start_downloads()
    
    def _on_cancel_clicked(self):
        """Handle cancel all button click."""
        if self.on_cancel_all:
            self.on_cancel_all()
    
    def _on_apply_quality_clicked(self):
        """Handle apply quality to all button click."""
        # Get the first ready video's selected quality
        first_ready_video = next(
            (v for v in self.videos if v.status == DownloadStatus.READY),
            None
        )
        
        if not first_ready_video:
            self.show_status("No videos with quality selection available", error=True)
            return
        
        # Get the first video's widget to find selected quality
        first_widget = self.video_widgets.get(first_ready_video.url)
        if not first_widget or not first_widget.quality_option_objects:
            self.show_status("No quality options available", error=True)
            return
        
        # Get selected quality label
        selected_label = first_widget.get_selected_quality()
        
        # Find the QualityOption object
        selected_quality_obj = None
        for quality_opt in first_widget.quality_option_objects:
            if quality_opt.label == selected_label:
                selected_quality_obj = quality_opt
                break
        
        if not selected_quality_obj:
            return
        
        # Get target quality preference (resolution from label)
        target_quality = selected_quality_obj.resolution
        if not target_quality:
            # Try to extract from label (e.g., "1080p (mp4)")
            import re
            match = re.search(r'(\d+)p', selected_label)
            if match:
                target_quality = match.group(1) + 'p'
            else:
                target_quality = selected_label
        
        # Apply to all ready videos
        applied_count = 0
        for video in self.videos:
            if video.status == DownloadStatus.READY and video.url in self.video_widgets:
                widget = self.video_widgets[video.url]
                
                if widget.quality_option_objects:
                    # Find closest quality match
                    from downloader import find_closest_quality
                    closest = find_closest_quality(widget.quality_option_objects, target_quality)
                    
                    if closest:
                        # Update the dropdown and video's selected quality
                        widget.quality_combo.set(closest.label)
                        video.selected_quality = closest.format_id
                        applied_count += 1
        
        self.show_status(f"Applied quality to {applied_count} video(s)")
    
    def _on_open_downloads_clicked(self):
        """Handle open downloads folder button click."""
        import os
        import subprocess
        import platform
        
        folder_path = self.settings.download_folder
        
        # Ensure folder exists
        self.settings.ensure_download_folder_exists()
        
        try:
            # Open folder in file explorer
            if platform.system() == 'Windows':
                os.startfile(folder_path)
            elif platform.system() == 'Darwin':  # macOS
                subprocess.run(['open', folder_path])
            else:  # Linux
                subprocess.run(['xdg-open', folder_path])
            
            self.show_status(f"Opened: {folder_path}")
        except Exception as e:
            self.show_status(f"Failed to open folder: {str(e)}", error=True)
    
    def _open_settings(self):
        """Open settings dialog."""
        SettingsDialog(self, self.settings, self._on_settings_saved)
    
    def _open_about(self):
        """Open about dialog."""
        AboutDialog(self)
    
    def _on_settings_saved(self, settings: Settings):
        """Handle settings saved."""
        self.settings = settings
        if self.on_settings_changed:
            self.on_settings_changed(settings)
    
    def _on_closing(self):
        """Handle window close event."""
        # Save window position
        self.settings.window_x = self.winfo_x()
        self.settings.window_y = self.winfo_y()
        self.settings.window_width = self.winfo_width()
        self.settings.window_height = self.winfo_height()
        self.settings.save()
        
        # Close window
        self.quit()
        self.destroy()
    
    def add_video_items(self, videos: List[VideoItem]):
        """Add video items to the list."""
        self.videos.extend(videos)
        
        # Create widgets for new videos
        for video in videos:
            self._create_video_widget(video)
        
        self._update_video_list()
        self.download_button.configure(state="normal")
        self.apply_quality_button.configure(state="normal")
    
    def _create_video_widget(self, video: VideoItem):
        """Create a widget for a video item."""
        if video.url in self.video_widgets:
            return  # Already exists
        
        # Create the widget
        widget = VideoRowWidget(
            self.video_list_scroll,
            video,
            on_remove=self._on_video_removed,
            on_retry=self._on_video_retry
        )
        
        # Add to grid (use len as row index)
        row_index = len(self.video_widgets)
        widget.grid(row=row_index, column=0, padx=5, pady=5, sticky="ew")
        
        # Store reference
        self.video_widgets[video.url] = widget
    
    def _on_video_retry(self, video: VideoItem):
        """Handle video retry request."""
        if self.on_retry_video:
            self.on_retry_video(video)
    
    def _on_video_removed(self, video: VideoItem):
        """Handle video removal request."""
        if video.url in self.video_widgets:
            # Remove widget
            widget = self.video_widgets.pop(video.url)
            widget.destroy()
            
            # Remove from videos list
            self.videos = [v for v in self.videos if v.url != video.url]
            
            # Rebuild video list to fix grid indices
            self._rebuild_video_list()
            
            self.show_status(f"Removed video")
    
    def _rebuild_video_list(self):
        """Rebuild the video list widgets with correct grid positions."""
        # Destroy all widgets
        for widget in self.video_widgets.values():
            widget.destroy()
        self.video_widgets.clear()
        
        # Recreate widgets
        for video in self.videos:
            self._create_video_widget(video)
        
        self._update_video_list()
    
    def update_video(self, url: str):
        """Update a specific video's display."""
        if url in self.video_widgets:
            self.video_widgets[url].update_display()
    
    def update_all_videos(self):
        """Update all video displays."""
        for widget in self.video_widgets.values():
            widget.update_display()
    
    def _update_video_list(self):
        """Update the video list display."""
        # Update title
        count = len(self.videos)
        self.video_list_scroll.configure(label_text=f"Videos ({count})")
        
        # Hide placeholder if we have videos
        if count > 0:
            self.placeholder_label.grid_remove()
        else:
            self.placeholder_label.grid()
    
    def show_status(self, message: str, error: bool = False):
        """
        Show status message.
        
        Args:
            message: Status message to display
            error: Whether this is an error message
        """
        self.status_label.configure(
            text=message,
            text_color="red" if error else "white"
        )


class SettingsDialog(ctk.CTkToplevel):
    """Settings dialog window."""
    
    def __init__(self, parent, settings: Settings, on_save: Callable[[Settings], None]):
        super().__init__(parent)
        
        self.settings = settings
        self.on_save = on_save
        
        # Window configuration
        self.title("Settings")
        self.geometry("600x700")
        self.resizable(False, False)
        
        # Make modal
        self.transient(parent)
        self.grab_set()
        
        # Build UI
        self._create_widgets()
        
        # Center on parent
        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{x}+{y}")
    
    def _create_widgets(self):
        """Create settings widgets."""
        # Scrollable frame for settings
        scroll_frame = ctk.CTkScrollableFrame(self)
        scroll_frame.pack(fill="both", expand=True, padx=10, pady=10)
        scroll_frame.grid_columnconfigure(1, weight=1)
        
        row = 0
        
        # Download folder
        ctk.CTkLabel(scroll_frame, text="Download Folder:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        folder_frame = ctk.CTkFrame(scroll_frame, fg_color="transparent")
        folder_frame.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="ew")
        folder_frame.grid_columnconfigure(0, weight=1)
        
        self.folder_entry = ctk.CTkEntry(folder_frame)
        self.folder_entry.insert(0, self.settings.download_folder)
        self.folder_entry.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        
        ctk.CTkButton(folder_frame, text="Browse", width=80, command=self._browse_folder).grid(
            row=0, column=1
        )
        row += 1
        
        # Output format
        ctk.CTkLabel(scroll_frame, text="Output Format:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.format_combo = ctk.CTkComboBox(
            scroll_frame,
            values=["mp4", "mkv", "webm", "mp3"],
            width=200
        )
        self.format_combo.set(self.settings.output_format)
        self.format_combo.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        row += 1
        
        # Filename template
        ctk.CTkLabel(scroll_frame, text="Filename Template:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.filename_entry = ctk.CTkEntry(scroll_frame)
        self.filename_entry.insert(0, self.settings.filename_template)
        self.filename_entry.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 5), sticky="ew")
        row += 1
        
        ctk.CTkLabel(
            scroll_frame,
            text="Use yt-dlp template syntax: %(title)s, %(uploader)s, %(upload_date)s, etc.",
            font=ctk.CTkFont(size=10),
            text_color="gray"
        ).grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        row += 1
        
        # Preferred quality
        ctk.CTkLabel(scroll_frame, text="Preferred Quality:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.quality_combo = ctk.CTkComboBox(
            scroll_frame,
            values=["2160p", "1440p", "1080p", "720p", "480p", "360p"],
            width=200
        )
        self.quality_combo.set(self.settings.prefer_quality)
        self.quality_combo.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        row += 1
        
        # Simultaneous downloads
        ctk.CTkLabel(scroll_frame, text="Simultaneous Downloads:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.workers_slider = ctk.CTkSlider(
            scroll_frame,
            from_=1,
            to=8,
            number_of_steps=7
        )
        self.workers_slider.set(self.settings.simultaneous_downloads)
        self.workers_slider.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 5), sticky="ew")
        row += 1
        
        self.workers_label = ctk.CTkLabel(scroll_frame, text=f"{self.settings.simultaneous_downloads}")
        self.workers_label.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        self.workers_slider.configure(command=lambda v: self.workers_label.configure(text=f"{int(v)}"))
        row += 1
        
        # Additional options
        ctk.CTkLabel(scroll_frame, text="Additional Options:", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.subtitles_check = ctk.CTkCheckBox(scroll_frame, text="Download subtitles")
        self.subtitles_check.grid(row=row, column=0, columnspan=2, padx=10, pady=5, sticky="w")
        if self.settings.download_subtitles:
            self.subtitles_check.select()
        row += 1
        
        self.thumbnails_check = ctk.CTkCheckBox(scroll_frame, text="Download thumbnails")
        self.thumbnails_check.grid(row=row, column=0, columnspan=2, padx=10, pady=5, sticky="w")
        if self.settings.download_thumbnails:
            self.thumbnails_check.select()
        row += 1
        
        self.metadata_check = ctk.CTkCheckBox(scroll_frame, text="Embed metadata")
        self.metadata_check.grid(row=row, column=0, columnspan=2, padx=10, pady=5, sticky="w")
        if self.settings.embed_metadata:
            self.metadata_check.select()
        row += 1
        
        # Cookies
        ctk.CTkLabel(scroll_frame, text="Browser Cookies (optional):", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        self.cookies_combo = ctk.CTkComboBox(
            scroll_frame,
            values=["None", "chrome", "firefox", "edge", "safari", "opera"],
            width=200
        )
        self.cookies_combo.set(self.settings.cookies_from_browser or "None")
        self.cookies_combo.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        row += 1
        
        # Cookies file (alternative to browser cookies)
        ctk.CTkLabel(scroll_frame, text="Cookies File (optional):", font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, padx=10, pady=(10, 5), sticky="w"
        )
        row += 1
        
        cookies_file_frame = ctk.CTkFrame(scroll_frame, fg_color="transparent")
        cookies_file_frame.grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 5), sticky="ew")
        cookies_file_frame.grid_columnconfigure(0, weight=1)
        
        self.cookies_file_entry = ctk.CTkEntry(
            cookies_file_frame,
            placeholder_text="Path to an exported cookies.txt"
        )
        if self.settings.cookies_file:
            self.cookies_file_entry.insert(0, self.settings.cookies_file)
        self.cookies_file_entry.grid(row=0, column=0, sticky="ew", padx=(0, 5))
        
        ctk.CTkButton(
            cookies_file_frame,
            text="Browse",
            command=self._browse_cookies_file,
            width=80
        ).grid(row=0, column=1)
        row += 1
        
        ctk.CTkLabel(
            scroll_frame,
            text="Netscape-format cookies.txt. Needed for Instagram posts that require a login.",
            font=ctk.CTkFont(size=10),
            text_color="gray",
            wraplength=520,
            justify="left"
        ).grid(row=row, column=0, columnspan=2, padx=10, pady=(0, 10), sticky="w")
        row += 1
        
        # Buttons
        button_frame = ctk.CTkFrame(self, fg_color="transparent")
        button_frame.pack(fill="x", padx=10, pady=(0, 10))
        
        ctk.CTkButton(
            button_frame,
            text="Save",
            command=self._save_settings,
            width=120
        ).pack(side="right", padx=5)
        
        ctk.CTkButton(
            button_frame,
            text="Cancel",
            command=self.destroy,
            width=120,
            fg_color="gray",
            hover_color="darkgray"
        ).pack(side="right", padx=5)
    
    def _browse_folder(self):
        """Open folder browser dialog."""
        folder = ctk.filedialog.askdirectory(
            title="Select Download Folder",
            initialdir=self.settings.download_folder
        )
        if folder:
            self.folder_entry.delete(0, "end")
            self.folder_entry.insert(0, folder)
    
    def _browse_cookies_file(self):
        """Open file browser dialog for a cookies.txt file."""
        path = ctk.filedialog.askopenfilename(
            title="Select cookies.txt",
            filetypes=[("Cookies file", "*.txt"), ("All files", "*.*")]
        )
        if path:
            self.cookies_file_entry.delete(0, "end")
            self.cookies_file_entry.insert(0, path)
    
    def _save_settings(self):
        """Save settings and close dialog."""
        # Update settings object
        self.settings.download_folder = self.folder_entry.get()
        self.settings.output_format = self.format_combo.get()
        self.settings.filename_template = self.filename_entry.get()
        self.settings.prefer_quality = self.quality_combo.get()
        self.settings.simultaneous_downloads = int(self.workers_slider.get())
        self.settings.download_subtitles = self.subtitles_check.get() == 1
        self.settings.download_thumbnails = self.thumbnails_check.get() == 1
        self.settings.embed_metadata = self.metadata_check.get() == 1
        
        cookies = self.cookies_combo.get()
        self.settings.cookies_from_browser = None if cookies == "None" else cookies
        
        cookies_file = self.cookies_file_entry.get().strip()
        self.settings.cookies_file = cookies_file or None
        
        # Save to file
        self.settings.save()
        
        # Callback
        self.on_save(self.settings)
        
        # Close dialog
        self.destroy()



class AboutDialog(ctk.CTkToplevel):
    """About dialog with app information and legal notice."""
    
    def __init__(self, parent):
        super().__init__(parent)
        
        # Window configuration
        self.title("About MultiGrab")
        self.geometry("600x700")
        self.resizable(False, False)
        
        # Make modal
        self.transient(parent)
        self.grab_set()
        
        # Build UI
        self._create_widgets()
        
        # Center on parent
        self.update_idletasks()
        x = parent.winfo_x() + (parent.winfo_width() - self.winfo_width()) // 2
        y = parent.winfo_y() + (parent.winfo_height() - self.winfo_height()) // 2
        self.geometry(f"+{x}+{y}")
    
    def _create_widgets(self):
        """Create about dialog widgets."""
        # Scrollable frame
        scroll_frame = ctk.CTkScrollableFrame(self)
        scroll_frame.pack(fill="both", expand=True, padx=20, pady=20)
        
        # App icon/title
        title_label = ctk.CTkLabel(
            scroll_frame,
            text="🎬 MultiGrab",
            font=ctk.CTkFont(size=32, weight="bold")
        )
        title_label.pack(pady=(0, 5))
        
        version_label = ctk.CTkLabel(
            scroll_frame,
            text="Version 1.0.0",
            font=ctk.CTkFont(size=14),
            text_color="gray"
        )
        version_label.pack(pady=(0, 20))
        
        # Description
        desc_label = ctk.CTkLabel(
            scroll_frame,
            text="Multi-Platform Video Downloader",
            font=ctk.CTkFont(size=16, weight="bold")
        )
        desc_label.pack(pady=(0, 10))
        
        desc_text = ctk.CTkLabel(
            scroll_frame,
            text="Download videos from YouTube, Instagram, TikTok, Twitter, Facebook,\nReddit, Pinterest, and 1000+ other platforms with parallel downloads,\nquality selection, and automatic error recovery.",
            font=ctk.CTkFont(size=12),
            justify="center"
        )
        desc_text.pack(pady=(0, 20))
        
        # Features
        features_label = ctk.CTkLabel(
            scroll_frame,
            text="✨ Features",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        features_label.pack(pady=(10, 5), anchor="w")
        
        features = [
            "✓ 1000+ supported platforms via yt-dlp",
            "✓ Parallel downloads (1-8 simultaneous)",
            "✓ Quality selection with smart matching",
            "✓ Automatic retry with exponential backoff",
            "✓ Real-time progress, speed, and ETA",
            "✓ Browser cookie integration",
            "✓ Custom filename templates",
            "✓ Dark/Light/System themes",
            "✓ Cross-platform (Windows, macOS, Linux)"
        ]
        
        for feature in features:
            feature_label = ctk.CTkLabel(
                scroll_frame,
                text=feature,
                font=ctk.CTkFont(size=11),
                anchor="w"
            )
            feature_label.pack(pady=2, anchor="w", padx=20)
        
        # Powered by
        powered_label = ctk.CTkLabel(
            scroll_frame,
            text="⚡ Powered By",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        powered_label.pack(pady=(20, 5), anchor="w")
        
        powered_items = [
            "• yt-dlp - Video download engine",
            "• CustomTkinter - Modern UI framework",
            "• FFmpeg - Video/audio processing",
            "• Python 3.8+ - Programming language"
        ]
        
        for item in powered_items:
            item_label = ctk.CTkLabel(
                scroll_frame,
                text=item,
                font=ctk.CTkFont(size=11),
                anchor="w"
            )
            item_label.pack(pady=2, anchor="w", padx=20)
        
        # Update yt-dlp button
        update_frame = ctk.CTkFrame(scroll_frame, fg_color="transparent")
        update_frame.pack(pady=(20, 10), fill="x")
        
        ctk.CTkLabel(
            update_frame,
            text="Keep yt-dlp updated for best compatibility:",
            font=ctk.CTkFont(size=11)
        ).pack(pady=(0, 5))
        
        self.update_button = ctk.CTkButton(
            update_frame,
            text="🔄 Update yt-dlp",
            command=self._update_ytdlp,
            width=200,
            fg_color="green",
            hover_color="darkgreen"
        )
        self.update_button.pack()
        
        self.update_status = ctk.CTkLabel(
            update_frame,
            text="",
            font=ctk.CTkFont(size=10),
            text_color="gray"
        )
        self.update_status.pack(pady=(5, 0))
        
        # Legal Notice
        legal_label = ctk.CTkLabel(
            scroll_frame,
            text="⚖️ Legal Notice",
            font=ctk.CTkFont(size=14, weight="bold")
        )
        legal_label.pack(pady=(20, 10), anchor="w")
        
        legal_text = ctk.CTkTextbox(
            scroll_frame,
            height=200,
            wrap="word",
            fg_color="gray20"
        )
        legal_text.pack(fill="x", pady=(0, 20))
        
        legal_content = """IMPORTANT: Users are responsible for complying with copyright laws and terms of service.

• Only download content you have permission to download
• Respect copyright and intellectual property rights
• Do not download copyrighted material without authorization
• Some platforms prohibit automated downloads in their Terms of Service

This tool is provided "AS IS" for personal use and educational purposes only.

The developers are not responsible for misuse of this software. By using MultiGrab, you agree to:
• Comply with all applicable laws and regulations
• Respect the rights of content creators
• Use the software ethically and legally

For more information, please read the full documentation and terms of service of the platforms you download from."""
        
        legal_text.insert("1.0", legal_content)
        legal_text.configure(state="disabled")
        
        # Close button
        close_button = ctk.CTkButton(
            scroll_frame,
            text="Close",
            command=self.destroy,
            width=120
        )
        close_button.pack(pady=(10, 0))
    
    def _update_ytdlp(self):
        """Update yt-dlp using pip."""
        import subprocess
        import threading
        
        self.update_button.configure(state="disabled", text="Updating...")
        self.update_status.configure(text="Please wait...", text_color="orange")
        
        def update_thread():
            try:
                # Run pip install -U yt-dlp
                result = subprocess.run(
                    ["pip", "install", "-U", "yt-dlp"],
                    capture_output=True,
                    text=True,
                    timeout=60
                )
                
                if result.returncode == 0:
                    self.after(0, lambda: self.update_status.configure(
                        text="✓ yt-dlp updated successfully!",
                        text_color="green"
                    ))
                else:
                    self.after(0, lambda: self.update_status.configure(
                        text="✗ Update failed. Try manually: pip install -U yt-dlp",
                        text_color="red"
                    ))
            
            except subprocess.TimeoutExpired:
                self.after(0, lambda: self.update_status.configure(
                    text="✗ Update timed out. Try manually: pip install -U yt-dlp",
                    text_color="red"
                ))
            
            except Exception as e:
                self.after(0, lambda: self.update_status.configure(
                    text=f"✗ Error: {str(e)}",
                    text_color="red"
                ))
            
            finally:
                self.after(0, lambda: self.update_button.configure(
                    state="normal",
                    text="🔄 Update yt-dlp"
                ))
        
        # Run update in background thread
        threading.Thread(target=update_thread, daemon=True).start()
