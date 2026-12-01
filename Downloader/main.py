"""
MultiGrab - Multi-Platform Video Downloader
Main entry point and application controller.
"""
import sys
import threading
from typing import List
from pathlib import Path

from gui import MultiGrabApp
from models import VideoItem, DownloadStatus
from downloader import DownloadManager
from config import Settings
from utils import detect_platform


class MultiGrabController:
    """Main application controller coordinating GUI and download manager."""
    
    def __init__(self):
        """Initialize the application controller."""
        # Create GUI
        self.app = MultiGrabApp()
        
        # Load settings
        self.settings = self.app.settings
        
        # Create download manager
        self.download_manager = DownloadManager(
            max_workers=self.settings.simultaneous_downloads
        )
        self.download_manager.start()
        
        # Set up GUI callbacks
        self.app.on_add_links = self.handle_add_links
        self.app.on_start_downloads = self.handle_start_downloads
        self.app.on_cancel_all = self.handle_cancel_all
        self.app.on_settings_changed = self.handle_settings_changed
        self.app.on_retry_video = self.handle_retry_video
        
        # Start progress polling
        self._poll_progress()
    
    def handle_add_links(self, urls: List[str]):
        """
        Handle adding new video links.
        
        Args:
            urls: List of video URLs to add
        """
        # Create VideoItem objects
        new_videos = []
        for url in urls:
            video = VideoItem(url=url)
            video.platform = detect_platform(url)
            new_videos.append(video)
        
        # Add to GUI
        self.app.add_video_items(new_videos)
        
        # Start fetching metadata in background
        for video in new_videos:
            threading.Thread(
                target=self._fetch_metadata_worker,
                args=(video,),
                daemon=True
            ).start()
        
        self.app.show_status(f"Fetching metadata for {len(new_videos)} video(s)...")
    
    def _fetch_metadata_worker(self, video: VideoItem):
        """
        Worker thread to fetch video metadata.
        
        Args:
            video: VideoItem to fetch metadata for
        """
        self.download_manager.fetch_metadata(video, self.settings.to_dict())
    
    def handle_start_downloads(self):
        """Handle starting all downloads."""
        # Ensure download folder exists
        self.settings.ensure_download_folder_exists()
        
        # Filter videos that are ready or still fetching metadata
        videos_to_download = [
            v for v in self.app.videos
            if v.include and v.status == DownloadStatus.READY
        ]
        pending_videos = [
            v for v in self.app.videos
            if v.include and v.status in [DownloadStatus.PENDING, DownloadStatus.FETCHING]
        ]
        
        if not videos_to_download and not pending_videos:
            self.app.show_status("No videos ready to download", error=True)
            return
        
        # Mark still-fetching videos to auto-start once metadata is ready
        for video in pending_videos:
            video.download_requested = True
        
        # Update UI
        self.app.download_button.configure(state="disabled")
        self.app.cancel_button.configure(state="normal")
        total_count = len(videos_to_download) + len(pending_videos)
        if pending_videos:
            self.app.show_status(
                f"Starting {len(videos_to_download)} download(s) ({len(pending_videos)} waiting for metadata)..."
            )
        else:
            self.app.show_status(f"Starting download of {total_count} video(s)...")
        
        # Submit ready download tasks to executor
        for video in videos_to_download:
            video.download_requested = False
            video.status = DownloadStatus.QUEUED
            self.app.update_video(video.url)
            self._submit_download(video)
    
    def _submit_download(self, video: VideoItem):
        """
        Submit a video download to the executor.
        
        Args:
            video: VideoItem to download
        """
        self.download_manager.executor.submit(
            self.download_manager.download_video,
            video,
            self.settings.to_dict()
        )
    
    def handle_cancel_all(self):
        """Handle cancelling all active downloads."""
        # Cancel all active downloads and clear pending auto-starts
        for video in self.app.videos:
            video.download_requested = False
            if video.status in [DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED]:
                self.download_manager.cancel_download(video.url)
        
        self.app.show_status("Cancelling all downloads...")
        self.app.cancel_button.configure(state="disabled")
    
    def handle_settings_changed(self, settings: Settings):
        """
        Handle settings being changed.
        
        Args:
            settings: Updated settings object
        """
        self.settings = settings
        
        # Restart download manager with new worker count if changed
        if self.download_manager.max_workers != settings.simultaneous_downloads:
            self.download_manager.shutdown(wait=False)
            self.download_manager = DownloadManager(
                max_workers=settings.simultaneous_downloads
            )
            self.download_manager.start()
        
        self.app.show_status("Settings saved")
    
    def handle_retry_video(self, video: VideoItem):
        """
        Handle retrying a failed video.
        
        Args:
            video: VideoItem to retry
        """
        self.app.show_status(f"Retrying: {video.title or video.url}")
        
        # Start fetching metadata again
        threading.Thread(
            target=self._fetch_metadata_worker,
            args=(video,),
            daemon=True
        ).start()
    
    def _poll_progress(self):
        """Poll the progress queue and update GUI."""
        # Process all available progress updates without letting one bad item drop the rest
        while not self.download_manager.progress_queue.empty():
            try:
                progress_data = self.download_manager.progress_queue.get_nowait()
                self._handle_progress_update(progress_data)
            except Exception as e:
                print(f"Error polling progress: {e}")
        
        # Schedule next poll
        self.app.after(100, self._poll_progress)
    
    def _handle_progress_update(self, data: dict):
        """
        Handle a progress update from the download manager.
        
        Args:
            data: Progress data dictionary
        """
        url = data.get('url')
        status = data.get('status')
        
        # Find the video
        video = next((v for v in self.app.videos if v.url == url), None)
        if not video:
            return
        
        # Handle playlist detection
        if status == 'playlist_detected':
            playlist_title = data.get('playlist_title', 'Unknown')
            playlist_count = data.get('playlist_count', 0)
            self.app.show_status(
                f"Playlist detected: '{playlist_title}' ({playlist_count} videos). Currently showing first video only."
            )
            return
        
        # Update video status based on progress data
        if isinstance(status, DownloadStatus):
            video.status = status
        
        # Update the widget display
        self.app.update_video(url)
        
        # Handle specific status updates
        if status == DownloadStatus.READY:
            metadata = data.get('metadata', {})
            
            # Populate quality options
            if video.available_formats:
                from downloader import get_available_qualities
                quality_options = get_available_qualities(video.available_formats)
                
                # Convert to labels for dropdown
                quality_labels = [q.label for q in quality_options]
                
                # Store quality options in video widget
                if url in self.app.video_widgets:
                    widget = self.app.video_widgets[url]
                    widget.set_quality_options(quality_labels)
                    
                    # Store the QualityOption objects for later use
                    widget.quality_option_objects = quality_options
                    
                    # Set default based on user preference
                    preferred = self.settings.prefer_quality
                    from downloader import find_closest_quality
                    default_quality = find_closest_quality(quality_options, preferred)
                    if default_quality:
                        widget.quality_combo.set(default_quality.label)
                        video.selected_quality = default_quality.format_id
            
            if video.download_requested and video.include:
                video.download_requested = False
                video.status = DownloadStatus.QUEUED
                self.app.update_video(url)
                self._submit_download(video)
                self.app.show_status(f"Starting download: {video.title or url}")
            else:
                self.app.show_status(f"Ready: {video.title or url}")
        
        elif status == DownloadStatus.FAILED:
            error = data.get('error', 'Unknown error')
            video.error_message = error
            can_retry = data.get('can_retry', False)
            
            # Auto-retry if possible
            if can_retry and video.can_retry():
                retry_count = data.get('retry_count', 0)
                self.app.show_status(f"Retrying {video.title or video.url} (attempt {retry_count}/{video.max_retries})...")
                
                # Wait a bit before retrying (exponential backoff)
                import time
                wait_time = min(2 ** (retry_count - 1), 10)  # 1s, 2s, 4s, max 10s
                threading.Timer(wait_time, lambda: self._submit_download(video)).start()
            else:
                video.download_requested = False
                self.app.show_status(f"Failed: {error}", error=True)
                self._check_all_complete()
        
        elif status == DownloadStatus.DOWNLOADING:
            progress = data.get('progress', 0)
            video.progress_percent = progress
            
            # Update overall progress
            self._update_overall_progress()
        
        elif status == DownloadStatus.COMPLETED:
            output_path = data.get('output_path')
            video.output_path = output_path
            message = data.get('message', '')
            status_text = f"Completed: {video.title or url}"
            if message:
                status_text += f" ({message})"
            self.app.show_status(status_text)
            
            # Auto-remove completed video after a short delay on the main thread
            self.app.after(2000, lambda v=video: self._auto_remove_video(v))
            
            # Check if all downloads are complete
            self._check_all_complete()
    
    def _auto_remove_video(self, video: VideoItem):
        """
        Auto-remove a completed video from the list.
        
        Args:
            video: VideoItem to remove
        """
        if video in self.app.videos and video.status == DownloadStatus.COMPLETED:
            # Remove from list
            self.app.videos.remove(video)
            
            # Remove widget
            if video.url in self.app.video_widgets:
                widget = self.app.video_widgets.pop(video.url)
                widget.destroy()
            
            # Rebuild list
            self.app._rebuild_video_list()
            
            if not self.app.videos:
                self.app.overall_progress.set(0)
            
            self.app.show_status(f"Removed completed video: {video.title or 'Video'}")
    
    def _update_overall_progress(self):
        """Update the overall progress bar."""
        if not self.app.videos:
            return
        
        downloading_videos = [
            v for v in self.app.videos
            if v.status in [DownloadStatus.DOWNLOADING, DownloadStatus.COMPLETED]
        ]
        
        if not downloading_videos:
            return
        
        total_progress = sum(v.progress_percent for v in downloading_videos)
        avg_progress = total_progress / len(downloading_videos)
        
        self.app.overall_progress.set(avg_progress / 100)
    
    def _check_all_complete(self):
        """Check if all downloads are complete and update UI."""
        active_downloads = [
            v for v in self.app.videos
            if v.status in [DownloadStatus.DOWNLOADING, DownloadStatus.QUEUED, DownloadStatus.MERGING]
            or (v.include and v.download_requested)
        ]
        
        if not active_downloads:
            # All downloads complete
            self.app.download_button.configure(state="normal")
            self.app.cancel_button.configure(state="disabled")
            
            completed_count = sum(
                1 for v in self.app.videos if v.status == DownloadStatus.COMPLETED
            )
            failed_count = sum(
                1 for v in self.app.videos if v.status == DownloadStatus.FAILED
            )
            
            self.app.show_status(
                f"All downloads complete! {completed_count} successful, {failed_count} failed"
            )
    
    def run(self):
        """Start the application main loop."""
        self.app.mainloop()
        
        # Cleanup on exit
        self.download_manager.shutdown(wait=False)


def main():
    """Application entry point."""
    try:
        controller = MultiGrabController()
        controller.run()
    except KeyboardInterrupt:
        print("\nApplication interrupted by user")
        sys.exit(0)
    except Exception as e:
        print(f"Fatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
