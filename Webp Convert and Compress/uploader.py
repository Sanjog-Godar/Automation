import csv
import json
import os
import re
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

import boto3
import customtkinter as ctk
from dotenv import load_dotenv

# Load environment variables from .env file
load_dotenv()


def natural_sort_key(text):
    """Generate a key for natural sorting (handles numbers properly)."""
    return [int(c) if c.isdigit() else c.lower() for c in re.split(r"(\d+)", text)]


# --- CONFIGURATION ---
ACCOUNT_ID = os.getenv("R2_ACCOUNT_ID")
ACCESS_KEY = os.getenv("R2_ACCESS_KEY")
SECRET_KEY = os.getenv("R2_SECRET_KEY")
BUCKET_NAME = os.getenv("R2_BUCKET_NAME")
BASE_URL = "https://cdn.cocassets.me"


# --- DESIGN TOKENS (MAX 2 CONTAINMENT LEVELS: bg + surface) ---
PALETTE = {
    "bg": ("#f4f5f7", "#14171c"),
    "surface": ("#ffffff", "#1c2027"),
    "hover": ("#ebedf0", "#222730"),
    "selected": ("#e3e8f0", "#262d38"),
    "border": ("#d0d7de", "#2e3540"),
    "text": ("#1b2028", "#eef1f5"),
    "muted": ("#57606a", "#9aa4b2"),
    "detail": ("#1a6fd4", "#5aa9ff"),
    "detail_hover": ("#155bb0", "#4295f5"),
    "detail_on_fill": ("#ffffff", "#0c1524"),
    "thumb": ("#b45f06", "#ffb54a"),
    "thumb_hover": ("#944d04", "#f0a230"),
    "thumb_on_fill": ("#ffffff", "#1a1204"),
    "success": ("#1e7e4f", "#4cc38a"),
    "success_hover": ("#17643e", "#3db079"),
    "success_on_fill": ("#ffffff", "#0f1714"),
    "danger": ("#c93c3c", "#ff7b7b"),
    "danger_hover": ("#a82e2e", "#f06262"),
    "danger_on_fill": ("#ffffff", "#1a0b0b"),
    "neutral_soft": ("#e9edf2", "#232932"),
    "neutral_soft_hover": ("#dde3ea", "#2b323d"),
    "detail_soft": ("#e4effc", "#1b2c40"),
    "detail_soft_hover": ("#d4e5fa", "#23394f"),
    "thumb_soft": ("#fbefdc", "#3a2c17"),
    "thumb_soft_hover": ("#f6e2c4", "#4a381e"),
    "success_soft": ("#e1f2e9", "#17301f"),
    "success_soft_hover": ("#cdebd9", "#1e3d29"),
    "danger_soft": ("#fbe6e6", "#3a1d1d"),
    "danger_soft_hover": ("#f7d3d3", "#4a2424"),
}


class UIFonts:
    """Typography hierarchy: 26px title, 18px heading, 15px body, 13px muted/mono."""

    FAMILY = "Segoe UI"
    MONO = "Consolas"

    @staticmethod
    def title():
        return ctk.CTkFont(family=UIFonts.FAMILY, size=26, weight="bold")

    @staticmethod
    def heading():
        return ctk.CTkFont(family=UIFonts.FAMILY, size=18, weight="bold")

    @staticmethod
    def body(weight="normal"):
        return ctk.CTkFont(family=UIFonts.FAMILY, size=15, weight=weight)

    @staticmethod
    def button():
        return ctk.CTkFont(family=UIFonts.FAMILY, size=14, weight="bold")

    @staticmethod
    def badge():
        return ctk.CTkFont(family=UIFonts.FAMILY, size=13, weight="bold")

    @staticmethod
    def caption():
        return ctk.CTkFont(family=UIFonts.FAMILY, size=13, weight="normal")

    @staticmethod
    def mono(size=14, weight="normal"):
        return ctk.CTkFont(family=UIFonts.MONO, size=size, weight=weight)


def make_divider(parent, orient="horizontal"):
    """Create a 1px hairline divider."""
    if orient == "vertical":
        return ctk.CTkFrame(parent, width=1, fg_color=PALETTE["border"], corner_radius=0)
    return ctk.CTkFrame(parent, height=1, fg_color=PALETTE["border"], corner_radius=0)


def make_text_button(parent, text, command, color_key="text", hover_color=None, width=None, solid=False):
    """Create a visible action button with a soft or solid fill, border, and hover highlight."""
    if width is None:
        width = max(64, int(len(text) * 8.2) + 26)

    accent_map = {
        "detail": ("detail_soft", "detail_soft_hover", "detail_hover", "detail_on_fill"),
        "thumb": ("thumb_soft", "thumb_soft_hover", "thumb_hover", "thumb_on_fill"),
        "success": ("success_soft", "success_soft_hover", "success_hover", "success_on_fill"),
        "danger": ("danger_soft", "danger_soft_hover", "danger_hover", "danger_on_fill"),
    }

    if solid and color_key in accent_map:
        fg_color = PALETTE[color_key]
        hover = PALETTE[accent_map[color_key][2]]
        text_color = PALETTE[accent_map[color_key][3]]
        border_width = 0
        border_color = fg_color
    else:
        soft_bg, soft_hover = (
            accent_map[color_key][:2] if color_key in accent_map else ("neutral_soft", "neutral_soft_hover")
        )
        fg_color = PALETTE[soft_bg]
        hover = hover_color or PALETTE[soft_hover]
        text_color = PALETTE["text"] if color_key in ("text", "muted") else PALETTE[color_key]
        border_width = 1
        border_color = PALETTE["border"]

    return ctk.CTkButton(
        parent,
        text=text,
        command=command,
        font=UIFonts.button(),
        height=32,
        width=width,
        corner_radius=8,
        border_width=border_width,
        border_color=border_color,
        fg_color=fg_color,
        hover_color=hover,
        text_color=text_color,
    )


class R2Uploader(ctk.CTk):
    def __init__(self):
        super().__init__()

        # Window configuration
        self.title("Cloudflare R2 dual uploader")
        self.geometry("1320x860")
        self.minsize(820, 640)

        # Theme state (light mode default)
        self.theme_mode = "light"
        ctk.set_appearance_mode(self.theme_mode)
        ctk.set_default_color_theme("blue")
        self.configure(fg_color=PALETTE["bg"])

        # R2 & cache state
        self.s3_client = None
        self.r2_folders = []
        self.search_results = []
        self.current_r2_path = ""
        self.folder_structure = {}
        self.r2_objects = []
        self.cache_file = Path(__file__).with_name("r2_cache.json")
        self.cache_loaded = False

        # Dual upload state
        self.detail_files = []
        self.detail_checkboxes = {}
        self.detail_r2_path = ""
        self.detail_dest_set = False
        self.thumbnail_files = []
        self.thumbnail_checkboxes = {}
        self.thumbnail_r2_path = ""
        self.thumbnail_dest_set = False

        # UI state
        self.is_uploading = False
        self.search_open = False
        self.selected_folder_row = None
        self._toast_after_id = None
        self._is_stacked = False
        self._folder_filter_after_id = None
        self._render_tokens = {}

        # Initialize R2 client
        self.init_r2_client()

        # Build flattened UI
        self.build_ui()

        # Responsive stacking on narrow windows
        self.bind("<Configure>", self._on_window_resize)

        # Load cached view first, then fall back to live listing
        self.after(200, self.load_initial_data)

    # =========================================================================
    # R2 CLIENT INITIALIZATION (CORE R2 LOGIC)
    # =========================================================================

    def init_r2_client(self):
        """Initialize R2 client with credentials from .env."""
        try:
            if not all([ACCOUNT_ID, ACCESS_KEY, SECRET_KEY, BUCKET_NAME]):
                messagebox.showerror(
                    "Configuration error",
                    "Missing credentials in .env file!\nPlease check R2_ACCOUNT_ID, R2_ACCESS_KEY, R2_SECRET_KEY, and R2_BUCKET_NAME.",
                )
                return

            self.s3_client = boto3.client(
                service_name="s3",
                endpoint_url=f"https://{ACCOUNT_ID}.r2.cloudflarestorage.com",
                aws_access_key_id=ACCESS_KEY,
                aws_secret_access_key=SECRET_KEY,
                region_name="auto",
            )
        except Exception as e:
            messagebox.showerror("Connection error", f"Failed to connect to R2: {str(e)}")

    # =========================================================================
    # FLATTENED TWO-PANE UI LAYER
    # =========================================================================

    def build_ui(self):
        """Build flat layout: fixed bottom bar + header + two-pane workspace + collapsible search."""
        # 1. Fixed bottom bar (always visible)
        self._build_bottom_bar()

        # 2. Non-blocking toast line above bottom bar
        self.toast_frame = ctk.CTkFrame(
            self,
            fg_color=PALETTE["surface"],
            border_width=1,
            border_color=PALETTE["border"],
            corner_radius=8,
        )
        self.toast_label = ctk.CTkLabel(
            self.toast_frame,
            text="",
            font=UIFonts.body(),
            text_color=PALETTE["text"],
            anchor="w",
        )
        self.toast_label.pack(side="left", padx=16, pady=8, fill="x", expand=True)

        # 3. Page root container (single level over bg)
        self.page = ctk.CTkFrame(self, fg_color="transparent")
        self.page.pack(fill="both", expand=True, padx=24, pady=(20, 12))

        self._build_header(self.page)
        make_divider(self.page).pack(fill="x", pady=(12, 16))

        # Collapsible Search & Delete panel (hidden by default; opens on demand)
        self._build_search_drawer(self.page)

        # Two-pane workspace (Left: R2 navigator, Right: Destinations + File pickers)
        self.workspace = ctk.CTkFrame(self.page, fg_color="transparent")
        self.workspace.pack(fill="both", expand=True, pady=(0, 8))
        self.workspace.grid_rowconfigure(0, weight=1)
        self.workspace.grid_columnconfigure(0, weight=4, uniform="pane")
        self.workspace.grid_columnconfigure(1, weight=0)
        self.workspace.grid_columnconfigure(2, weight=6, uniform="pane")

        self.left_pane = ctk.CTkFrame(self.workspace, fg_color=PALETTE["surface"], corner_radius=12)
        self.left_pane.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        self.pane_divider = make_divider(self.workspace, orient="vertical")
        self.pane_divider.grid(row=0, column=1, sticky="ns", pady=8)

        self.right_pane = ctk.CTkFrame(self.workspace, fg_color=PALETTE["surface"], corner_radius=12)
        self.right_pane.grid(row=0, column=2, sticky="nsew", padx=(12, 0))

        self._build_left_navigator(self.left_pane)
        self._build_right_workspace(self.right_pane)

    def _build_header(self, parent):
        """Plain header on page background: title, subtitle, Search toggle, Switch theme."""
        header = ctk.CTkFrame(parent, fg_color="transparent")
        header.pack(fill="x")

        left = ctk.CTkFrame(header, fg_color="transparent")
        left.pack(side="left", fill="x", expand=True)

        ctk.CTkLabel(
            left,
            text="Cloudflare R2 dual uploader",
            font=UIFonts.title(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            left,
            text="Upload detail images and thumbnails to separate R2 folders in one go.",
            font=UIFonts.body(),
            text_color=PALETTE["muted"],
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        right = ctk.CTkFrame(header, fg_color="transparent")
        right.pack(side="right", anchor="n")

        self.search_toggle_btn = make_text_button(
            right,
            text="Search & delete files",
            command=self.toggle_search_drawer,
            color_key="detail",
        )
        self.search_toggle_btn.pack(side="left", padx=(0, 8))

        self.theme_button = make_text_button(
            right,
            text="Switch theme",
            command=self.toggle_theme,
            color_key="text",
        )
        self.theme_button.pack(side="left")

    def _build_search_drawer(self, parent):
        """Collapsible search and delete area (only shown when toggled open)."""
        self.search_drawer = ctk.CTkFrame(parent, fg_color=PALETTE["surface"], corner_radius=12)
        inner = ctk.CTkFrame(self.search_drawer, fg_color="transparent")
        inner.pack(fill="x", padx=20, pady=16)

        top = ctk.CTkFrame(inner, fg_color="transparent")
        top.pack(fill="x", pady=(0, 8))

        ctk.CTkLabel(
            top,
            text="Search and delete files",
            font=UIFonts.heading(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(side="left")

        make_text_button(top, "Close", self.toggle_search_drawer, color_key="muted").pack(side="right")

        row = ctk.CTkFrame(inner, fg_color="transparent")
        row.pack(fill="x", pady=(0, 8))

        self.search_entry = ctk.CTkEntry(
            row,
            placeholder_text="Enter filename to search (e.g., 746.webp)...",
            font=UIFonts.mono(14),
            height=38,
            corner_radius=8,
            fg_color=PALETTE["bg"],
            border_color=PALETTE["border"],
            text_color=PALETTE["text"],
        )
        self.search_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.search_entry.bind("<Return>", lambda _e: self.search_files())

        ctk.CTkButton(
            row,
            text="Search",
            command=self.search_files,
            font=UIFonts.button(),
            height=38,
            width=92,
            corner_radius=8,
            fg_color=PALETTE["detail"],
            hover_color=PALETTE["detail_hover"],
            text_color=PALETTE["detail_on_fill"],
        ).pack(side="left", padx=(0, 4))

        make_text_button(row, "Clear", self.clear_search, color_key="muted").pack(side="left")

        self.search_count_label = ctk.CTkLabel(
            inner,
            text="No search yet. Enter a filename and select Search.",
            font=UIFonts.caption(),
            text_color=PALETTE["muted"],
            anchor="w",
        )
        self.search_count_label.pack(fill="x", pady=(0, 4))

        self.search_results_frame = ctk.CTkScrollableFrame(
            inner,
            height=150,
            fg_color="transparent",
            corner_radius=0,
        )
        self.search_results_frame.pack(fill="x")
        self.search_results_frame._parent_canvas.configure(yscrollincrement=40)
        self._render_search_empty_state()

    def _build_left_navigator(self, parent):
        """Left pane: R2 folder navigator (breadcrumb, actions, filter, plain folder list, new folder)."""
        inner = ctk.CTkFrame(parent, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=20)

        # Heading + action links on same line
        head = ctk.CTkFrame(inner, fg_color="transparent")
        head.pack(fill="x", pady=(0, 6))

        ctk.CTkLabel(
            head,
            text="R2 folders",
            font=UIFonts.heading(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(side="left")

        self.delete_folder_button = make_text_button(
            head,
            text="Delete folder",
            command=self.confirm_delete_folder,
            color_key="danger",
        )
        self.delete_folder_button.configure(state="disabled")
        self.delete_folder_button.pack(side="right")

        self.refresh_button = make_text_button(head, "Refresh", self.load_r2_folders, color_key="muted")
        self.refresh_button.pack(side="right", padx=(0, 4))

        self.root_button = make_text_button(head, "Root", self.go_to_root, color_key="muted")
        self.root_button.pack(side="right", padx=(0, 4))

        self.back_button = make_text_button(head, "Go up", self.go_up_folder, color_key="muted")
        self.back_button.configure(state="disabled")
        self.back_button.pack(side="right", padx=(0, 4))

        # Monospace breadcrumb (plain text, no box)
        self.location_label = ctk.CTkLabel(
            inner,
            text=f"{BUCKET_NAME}/ (root)" if BUCKET_NAME else "(root)",
            font=UIFonts.mono(13),
            text_color=PALETTE["muted"],
            anchor="w",
        )
        self.location_label.pack(fill="x", pady=(0, 12))

        # Filter input + Clear
        filter_row = ctk.CTkFrame(inner, fg_color="transparent")
        filter_row.pack(fill="x", pady=(0, 8))

        self.folder_search_entry = ctk.CTkEntry(
            filter_row,
            placeholder_text="Filter folders...",
            font=UIFonts.body(),
            height=36,
            corner_radius=8,
            fg_color=PALETTE["bg"],
            border_color=PALETTE["border"],
            text_color=PALETTE["text"],
        )
        self.folder_search_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))

        self.folder_search_entry.bind("<KeyRelease>", self._on_folder_filter_change)

        make_text_button(filter_row, "Clear", self.clear_folder_search, color_key="muted").pack(side="left", padx=(4, 0))

        make_divider(inner).pack(fill="x", pady=(4, 4))

        # Plain scrollable folder list (no outer border)
        self.r2_folders_frame = ctk.CTkScrollableFrame(
            inner,
            fg_color="transparent",
            corner_radius=0,
        )
        self.r2_folders_frame.pack(fill="both", expand=True, pady=(0, 12))
        self.r2_folders_frame._parent_canvas.configure(yscrollincrement=40)

        make_divider(inner).pack(fill="x", pady=(0, 12))

        # New folder row
        new_row = ctk.CTkFrame(inner, fg_color="transparent")
        new_row.pack(fill="x")

        self.new_folder_entry = ctk.CTkEntry(
            new_row,
            placeholder_text="New folder name (e.g., th19)",
            font=UIFonts.mono(14),
            height=38,
            corner_radius=8,
            fg_color=PALETTE["bg"],
            border_color=PALETTE["border"],
            text_color=PALETTE["text"],
        )
        self.new_folder_entry.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.new_folder_entry.bind("<Return>", lambda _e: self.create_and_enter_folder())

        make_text_button(new_row, "Create", self.create_and_enter_folder, color_key="success", solid=True).pack(side="left")

    def _build_right_workspace(self, parent):
        """Right pane: slim destination lines on top + side-by-side Detail/Thumbnail open file lists."""
        inner = ctk.CTkFrame(parent, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=20)

        # --- Destinations (two slim 1-line rows) ---
        ctk.CTkLabel(
            inner,
            text="R2 destinations",
            font=UIFonts.heading(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        self.detail_dest_label = self._build_destination_line(
            parent=inner,
            label="Detail:",
            accent_key="detail",
            on_change=self.set_detail_destination,
        )
        self.thumb_dest_label = self._build_destination_line(
            parent=inner,
            label="Thumbnail:",
            accent_key="thumb",
            on_change=self.set_thumbnail_destination,
        )

        make_divider(inner).pack(fill="x", pady=(16, 20))

        # --- Local file pickers (two open columns: Detail blue | Thumbnail amber) ---
        self.files_grid = ctk.CTkFrame(inner, fg_color="transparent")
        self.files_grid.pack(fill="both", expand=True)
        self.files_grid.grid_rowconfigure(0, weight=1)
        self.files_grid.grid_columnconfigure(0, weight=1, uniform="files")
        self.files_grid.grid_columnconfigure(1, weight=1, uniform="files")

        (
            self.detail_file_panel,
            self.detail_file_count_label,
            self.detail_folder_label,
            self.detail_file_list_frame,
        ) = self._build_open_file_column(
            parent=self.files_grid,
            title="Detail images",
            accent_key="detail",
            on_add_folder=self.select_detail_folder,
            on_add_files=self.select_detail_files,
            on_select_all=self.select_all_detail_files,
            on_select_none=self.deselect_all_detail_files,
        )
        self.detail_file_panel.grid(row=0, column=0, sticky="nsew", padx=(0, 12))

        (
            self.thumb_file_panel,
            self.thumb_file_count_label,
            self.thumb_folder_label,
            self.thumb_file_list_frame,
        ) = self._build_open_file_column(
            parent=self.files_grid,
            title="Thumbnail images",
            accent_key="thumb",
            on_add_folder=self.select_thumbnail_folder,
            on_add_files=self.select_thumbnail_files,
            on_select_all=self.select_all_thumbnail_files,
            on_select_none=self.deselect_all_thumbnail_files,
        )
        self.thumb_file_panel.grid(row=0, column=1, sticky="nsew", padx=(12, 0))

        self.display_detail_files()
        self.display_thumbnail_files()

    def _build_destination_line(self, parent, label, accent_key, on_change):
        """Slim 1-line destination row: colored dot, label, monospace path, and 'Change' text button."""
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(fill="x", pady=4)

        dot = ctk.CTkFrame(row, width=10, height=10, corner_radius=5, fg_color=PALETTE[accent_key])
        dot.pack(side="left", padx=(0, 8))
        dot.pack_propagate(False)

        ctk.CTkLabel(
            row,
            text=label,
            font=UIFonts.body("bold"),
            text_color=PALETTE["text"],
            width=90,
            anchor="w",
        ).pack(side="left")

        path_label = ctk.CTkLabel(
            row,
            text="Not set (required)",
            font=UIFonts.mono(13),
            text_color=PALETTE["muted"],
            anchor="w",
        )
        path_label.pack(side="left", fill="x", expand=True, padx=(4, 8))

        make_text_button(row, "Change", on_change, color_key=accent_key).pack(side="right")

        return path_label

    def _build_open_file_column(
        self,
        parent,
        title,
        accent_key,
        on_add_folder,
        on_add_files,
        on_select_all,
        on_select_none,
    ):
        """Open file picker column: 3px left rule, heading + count, inline text actions, borderless checklist."""
        col = ctk.CTkFrame(parent, fg_color="transparent")

        # Heading row with 3px left accent rule + count
        head = ctk.CTkFrame(col, fg_color="transparent")
        head.pack(fill="x", pady=(0, 6))

        rule = ctk.CTkFrame(head, width=3, height=20, fg_color=PALETTE[accent_key], corner_radius=2)
        rule.pack(side="left", padx=(0, 8))

        ctk.CTkLabel(
            head,
            text=title,
            font=UIFonts.heading(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(side="left")

        count_label = ctk.CTkLabel(
            head,
            text="0 of 0",
            font=UIFonts.badge(),
            text_color=PALETTE["text"],
            fg_color=PALETTE["neutral_soft"],
            corner_radius=10,
            width=68,
            height=24,
            anchor="center",
        )
        count_label.pack(side="right")

        # Single-line action bar
        actions = ctk.CTkFrame(col, fg_color="transparent")
        actions.pack(fill="x", pady=(0, 6))

        make_text_button(actions, "Add folder", on_add_folder, color_key=accent_key, solid=True).pack(
            side="left", padx=(0, 6)
        )
        make_text_button(actions, "Add files", on_add_files, color_key=accent_key, solid=True).pack(
            side="left", padx=(0, 8)
        )
        make_text_button(actions, "All", on_select_all, color_key="muted").pack(side="right")
        make_text_button(actions, "None", on_select_none, color_key="muted").pack(side="right", padx=(0, 2))

        source_label = ctk.CTkLabel(
            col,
            text="",
            font=UIFonts.mono(13),
            text_color=PALETTE["muted"],
            anchor="w",
        )
        source_label.pack(fill="x", pady=(0, 6))

        make_divider(col).pack(fill="x", pady=(0, 4))

        # Open borderless checklist
        file_list_frame = ctk.CTkScrollableFrame(
            col,
            fg_color="transparent",
            corner_radius=0,
        )
        file_list_frame.pack(fill="both", expand=True)
        file_list_frame._parent_canvas.configure(yscrollincrement=40)

        return col, count_label, source_label, file_list_frame

    def _build_bottom_bar(self):
        """Fixed bottom bar: primary green Upload to R2, Clear all, status, percentage, progress bar."""
        bar = ctk.CTkFrame(self, fg_color=PALETTE["surface"], corner_radius=0)
        bar.pack(side="bottom", fill="x")

        make_divider(bar).pack(fill="x")

        inner = ctk.CTkFrame(bar, fg_color="transparent")
        inner.pack(fill="x", padx=24, pady=12)

        self.upload_button = ctk.CTkButton(
            inner,
            text="Upload to R2",
            command=self.confirm_upload,
            font=UIFonts.button(),
            height=44,
            width=170,
            corner_radius=10,
            fg_color=PALETTE["success"],
            hover_color=PALETTE["success_hover"],
            text_color=PALETTE["success_on_fill"],
        )
        self.upload_button.pack(side="left", padx=(0, 8))

        self.cancel_button = make_text_button(inner, "Clear all", self.clear_selection, color_key="muted")
        self.cancel_button.pack(side="left")

        progress_box = ctk.CTkFrame(inner, fg_color="transparent")
        progress_box.pack(side="right", fill="x", expand=True, padx=(24, 0))

        top_status = ctk.CTkFrame(progress_box, fg_color="transparent")
        top_status.pack(fill="x", pady=(0, 6))

        self.progress_label = ctk.CTkLabel(
            top_status,
            text="Ready",
            font=UIFonts.body(),
            text_color=PALETTE["text"],
            anchor="w",
        )
        self.progress_label.pack(side="left", fill="x", expand=True)

        self.progress_percent_label = ctk.CTkLabel(
            top_status,
            text="0%",
            font=UIFonts.badge(),
            text_color=PALETTE["text"],
            fg_color=PALETTE["neutral_soft"],
            corner_radius=10,
            width=56,
            height=24,
            anchor="center",
        )
        self.progress_percent_label.pack(side="right", padx=(12, 0))

        self.progress_bar = ctk.CTkProgressBar(
            progress_box,
            height=8,
            corner_radius=4,
            progress_color=PALETTE["success"],
            fg_color=PALETTE["bg"],
        )
        self.progress_bar.pack(fill="x")
        self.progress_bar.set(0)

    def _on_window_resize(self, event):
        """Stack panes vertically when the window is narrow."""
        if event.widget is not self:
            return
        should_stack = event.width < 980
        if should_stack == self._is_stacked:
            return
        self._is_stacked = should_stack

        if should_stack:
            self.pane_divider.grid_forget()
            self.workspace.grid_columnconfigure(2, weight=0, uniform="")
            self.workspace.grid_rowconfigure(0, weight=1)
            self.workspace.grid_rowconfigure(1, weight=1)
            self.left_pane.grid(row=0, column=0, columnspan=3, sticky="nsew", padx=0, pady=(0, 12))
            self.right_pane.grid(row=1, column=0, columnspan=3, sticky="nsew", padx=0, pady=0)
        else:
            self.workspace.grid_rowconfigure(1, weight=0)
            self.workspace.grid_columnconfigure(2, weight=6, uniform="pane")
            self.left_pane.grid(row=0, column=0, columnspan=1, sticky="nsew", padx=(0, 12), pady=0)
            self.pane_divider.grid(row=0, column=1, sticky="ns", pady=8)
            self.right_pane.grid(row=0, column=2, columnspan=1, sticky="nsew", padx=(12, 0), pady=0)

    def toggle_theme(self):
        """Toggle between light and dark themes."""
        self.theme_mode = "dark" if self.theme_mode == "light" else "light"
        ctk.set_appearance_mode(self.theme_mode)
        self.show_toast(f"Switched to {self.theme_mode} theme.")

    def toggle_search_drawer(self):
        """Show or hide the Search and delete files panel."""
        if self.search_open:
            self.search_drawer.pack_forget()
            self.search_open = False
            self.search_toggle_btn.configure(text="Search & delete files")
        else:
            self.search_drawer.pack(fill="x", pady=(0, 16), before=self.workspace)
            self.search_open = True
            self.search_toggle_btn.configure(text="Hide search")
            self.search_entry.focus_set()

    def show_toast(self, message, kind="info", duration_ms=3500):
        """Display a non-blocking status toast above the bottom bar."""
        border_map = {
            "info": PALETTE["border"],
            "success": PALETTE["success"],
            "warning": PALETTE["thumb"],
            "error": PALETTE["danger"],
        }
        self.toast_frame.configure(border_color=border_map.get(kind, PALETTE["border"]))
        self.toast_label.configure(text=message)
        self.toast_frame.pack(side="bottom", fill="x", padx=24, pady=(0, 8))

        if self._toast_after_id is not None:
            try:
                self.after_cancel(self._toast_after_id)
            except Exception:
                pass
        self._toast_after_id = self.after(duration_ms, self._hide_toast)

    def _hide_toast(self):
        self.toast_frame.pack_forget()
        self._toast_after_id = None

    def _set_progress(self, fraction, status_text=None):
        """Update progress bar, percentage label, and optional status text."""
        clamped = max(0.0, min(1.0, float(fraction)))
        self.progress_bar.set(clamped)
        active = clamped > 0
        self.progress_percent_label.configure(
            text=f"{int(round(clamped * 100))}%",
            text_color=PALETTE["success"] if active else PALETTE["text"],
            fg_color=PALETTE["success_soft"] if active else PALETTE["neutral_soft"],
        )
        if status_text is not None:
            self.progress_label.configure(text=status_text)

    # =========================================================================
    # R2 CACHE & FOLDER NAVIGATION LOGIC
    # =========================================================================

    def load_initial_data(self):
        """Load cached R2 view on startup if available, otherwise fetch live from R2."""
        self.load_cache_on_start()
        if not self.r2_objects and self.s3_client:
            self.load_r2_folders()

    def load_r2_folders(self):
        """Load and display folders from R2 bucket."""
        if not self.s3_client:
            self.show_toast("R2 client not initialized. Check your .env credentials.", kind="error")
            return

        self.progress_label.configure(text="Loading R2 folders...")
        threading.Thread(target=self._fetch_r2_folders, daemon=True).start()

    def load_cache_on_start(self):
        """Load cached R2 object list from disk if present."""
        if not self.cache_file.exists():
            return

        try:
            with self.cache_file.open("r", encoding="utf-8") as f:
                data = json.load(f)

            objects = data.get("objects", [])
            if not isinstance(objects, list):
                return

            self.r2_objects = []
            for obj in objects:
                key = obj.get("key") or obj.get("Key")
                if not key:
                    continue
                self.r2_objects.append(
                    {
                        "key": key,
                        "size": obj.get("size", 0),
                        "last_modified": obj.get("last_modified"),
                    }
                )

            if self.r2_objects:
                self.cache_loaded = True
                self.rebuild_folder_cache()
                self._update_r2_folders_display()
                self.progress_label.configure(text="Ready (cached R2 view)")
        except Exception:
            self.r2_objects = []
            self.cache_loaded = False

    def rebuild_folder_cache(self):
        """Rebuild folder list and hierarchical structure from cached objects."""
        folders = set()

        for obj in self.r2_objects:
            key = obj.get("key") or obj.get("Key")
            if not key:
                continue
            if "/" in key:
                parts = key.split("/")
                for i in range(len(parts) - 1):
                    folder_path = "/".join(parts[: i + 1])
                    folders.add(folder_path)

        self.r2_folders = sorted(list(folders))

        self.folder_structure = {}
        for folder in self.r2_folders:
            parts = folder.split("/")
            current = self.folder_structure
            for part in parts:
                if part not in current:
                    current[part] = {}
                current = current[part]

    def _fetch_r2_folders(self):
        """Fetch folders from R2 in background thread."""
        try:
            paginator = self.s3_client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=BUCKET_NAME)

            self.r2_objects = []
            for page in pages:
                for obj in page.get("Contents", []):
                    self.r2_objects.append(
                        {
                            "key": obj.get("Key"),
                            "size": obj.get("Size", 0),
                            "last_modified": obj.get("LastModified"),
                        }
                    )

            self.rebuild_folder_cache()
            self.save_cache_to_disk()

            def on_done():
                self._update_r2_folders_display()
                self.progress_label.configure(text="Ready")
                self.show_toast("R2 folders refreshed.", kind="success")

            self.after(0, on_done)

        except Exception as e:
            err = str(e)
            self.after(0, lambda: self.progress_label.configure(text="Failed to load R2 folders"))
            self.after(0, lambda: self.show_toast(f"Failed to load folders: {err}", kind="error"))

    def save_cache_to_disk(self):
        """Save current R2 object cache to disk."""
        try:
            data = {
                "objects": [
                    {
                        "key": obj.get("key") or obj.get("Key"),
                        "size": obj.get("size", 0),
                        "last_modified": str(obj.get("last_modified")) if obj.get("last_modified") else None,
                    }
                    for obj in self.r2_objects
                    if (obj.get("key") or obj.get("Key"))
                ]
            }
            with self.cache_file.open("w", encoding="utf-8") as f:
                json.dump(data, f)
        except Exception:
            pass

    def _is_descendant(self, widget, ancestor):
        """Return True if widget is ancestor or inside ancestor."""
        curr = widget
        while curr is not None:
            if curr is ancestor:
                return True
            curr = getattr(curr, "master", None)
        return False

    def _update_r2_folders_display(self):
        """Render folder rows with always-visible action buttons."""
        for widget in self.r2_folders_frame.winfo_children():
            widget.destroy()
        self.selected_folder_row = None

        current_folders = self.get_folders_at_current_level()
        search_term = self.folder_search_entry.get().strip().lower()

        if search_term:
            current_folders = [f for f in current_folders if search_term in f.lower()]

        if not current_folders:
            msg = (
                f"No folders match '{self.folder_search_entry.get().strip()}'."
                if search_term
                else "No subfolders at this location."
            )
            ctk.CTkLabel(
                self.r2_folders_frame,
                text=msg,
                font=UIFonts.body(),
                text_color=PALETTE["muted"],
            ).pack(pady=24)
        else:
            for folder in sorted(current_folders, key=natural_sort_key):
                full_folder_path = f"{self.current_r2_path}/{folder}" if self.current_r2_path else folder

                row = ctk.CTkFrame(
                    self.r2_folders_frame,
                    fg_color="transparent",
                    corner_radius=8,
                )
                row.pack(fill="x", pady=2)
                tk.Frame.configure(row, takefocus=1)

                # Actions are always visible and packed once, so no hover repacking
                actions = ctk.CTkFrame(row, fg_color="transparent")
                actions.pack(side="right", padx=(4, 6), pady=4)

                make_text_button(
                    actions,
                    "Set detail",
                    lambda p=full_folder_path: self.set_detail_destination(p),
                    color_key="detail",
                ).pack(side="left", padx=(0, 4))

                make_text_button(
                    actions,
                    "Set thumb",
                    lambda p=full_folder_path: self.set_thumbnail_destination(p),
                    color_key="thumb",
                ).pack(side="left", padx=(0, 4))

                make_text_button(
                    actions,
                    "Open",
                    lambda f=folder: self.enter_folder(f),
                    color_key="muted",
                ).pack(side="left")

                label = ctk.CTkLabel(
                    row,
                    text=f"📁  {folder}",
                    font=UIFonts.mono(14),
                    text_color=PALETTE["text"],
                    anchor="w",
                )
                label.pack(side="left", fill="x", expand=True, padx=10, pady=8)

                make_divider(self.r2_folders_frame).pack(fill="x", padx=6)

                def select_row(_e=None, r=row):
                    if self.selected_folder_row is not None and self.selected_folder_row is not r:
                        prev = self.selected_folder_row
                        if prev.winfo_exists():
                            prev.configure(fg_color="transparent")
                    self.selected_folder_row = r
                    r.configure(fg_color=PALETTE["selected"])

                label.bind("<Button-1>", select_row)
                label.bind("<Double-Button-1>", lambda _e, f=folder: self.enter_folder(f))
                row.bind("<Return>", lambda _e, f=folder: self.enter_folder(f))

        if self.current_r2_path:
            self.location_label.configure(text=f"{BUCKET_NAME}/{self.current_r2_path}/")
            self.back_button.configure(state="normal")
            self.delete_folder_button.configure(state="normal")
        else:
            self.location_label.configure(text=f"{BUCKET_NAME}/ (root)" if BUCKET_NAME else "(root)")
            self.back_button.configure(state="disabled")
            self.delete_folder_button.configure(state="disabled")

    def get_folders_at_current_level(self):
        """Get list of folders at the current navigation level."""
        folders = set()
        if not self.current_r2_path:
            for folder in self.r2_folders:
                folders.add(folder.split("/")[0] if "/" in folder else folder)
            return folders

        prefix = self.current_r2_path + "/"
        for folder in self.r2_folders:
            if folder.startswith(prefix) and folder != self.current_r2_path:
                remaining = folder[len(prefix) :]
                folders.add(remaining.split("/")[0] if "/" in remaining else remaining)
        return folders

    def enter_folder(self, folder_name):
        """Navigate into a folder."""
        if self.current_r2_path:
            self.current_r2_path = f"{self.current_r2_path}/{folder_name}"
        else:
            self.current_r2_path = folder_name
        self._update_r2_folders_display()

    def go_up_folder(self):
        """Navigate up one folder level."""
        if not self.current_r2_path:
            return
        if "/" in self.current_r2_path:
            self.current_r2_path = "/".join(self.current_r2_path.split("/")[:-1])
        else:
            self.current_r2_path = ""
        self._update_r2_folders_display()

    def go_to_root(self):
        """Navigate back to bucket root."""
        self.current_r2_path = ""
        self._update_r2_folders_display()

    def _on_folder_filter_change(self, _event=None):
        """Debounce folder filter typing to keep the UI responsive."""
        if self._folder_filter_after_id is not None:
            try:
                self.after_cancel(self._folder_filter_after_id)
            except Exception:
                pass
        self._folder_filter_after_id = self.after(180, self._apply_folder_filter)

    def _apply_folder_filter(self):
        self._folder_filter_after_id = None
        self._update_r2_folders_display()

    def clear_folder_search(self):
        """Clear folder filter box."""
        self.folder_search_entry.delete(0, "end")
        self._update_r2_folders_display()

    def confirm_delete_folder(self):
        """Ask for confirmation before deleting the current R2 folder and all contents."""
        if not self.current_r2_path:
            self.show_toast("You cannot delete the root bucket.", kind="warning")
            return

        if not self.s3_client:
            self.show_toast("R2 client not initialized. Check your .env credentials.", kind="error")
            return

        folder_path = self.current_r2_path
        message = (
            f"Are you sure you want to delete this folder and ALL files inside it?\n\n"
            f"Bucket: {BUCKET_NAME}\n"
            f"Folder: {folder_path}/\n\n"
            "This action cannot be undone."
        )

        if not messagebox.askyesno("Confirm folder delete", message):
            return

        self.delete_folder_button.configure(state="disabled")
        self.progress_label.configure(text=f"Deleting folder '{folder_path}/'...")

        threading.Thread(
            target=self._delete_folder_thread,
            args=(folder_path,),
            daemon=True,
        ).start()

    def _delete_folder_thread(self, folder_path):
        """Background deletion of a folder and all its contents from R2."""
        try:
            prefix = folder_path.rstrip("/") + "/"

            if self.r2_objects:
                keys_to_delete = [
                    (o.get("key") or o.get("Key"))
                    for o in self.r2_objects
                    if (o.get("key") or o.get("Key", "")).startswith(prefix)
                ]
            else:
                paginator = self.s3_client.get_paginator("list_objects_v2")
                pages = paginator.paginate(Bucket=BUCKET_NAME, Prefix=prefix)
                keys_to_delete = []
                for page in pages:
                    for obj in page.get("Contents", []):
                        keys_to_delete.append(obj["Key"])

            if not keys_to_delete:
                try:
                    self.s3_client.delete_object(Bucket=BUCKET_NAME, Key=folder_path)
                except Exception:
                    pass
            else:
                for i in range(0, len(keys_to_delete), 1000):
                    batch = keys_to_delete[i : i + 1000]
                    delete_spec = {"Objects": [{"Key": k} for k in batch]}
                    self.s3_client.delete_objects(Bucket=BUCKET_NAME, Delete=delete_spec)

            def on_success():
                if "/" in folder_path:
                    self.current_r2_path = "/".join(folder_path.split("/")[:-1])
                else:
                    self.current_r2_path = ""

                if self.r2_objects:
                    to_remove = set(keys_to_delete)
                    self.r2_objects = [
                        o for o in self.r2_objects if (o.get("key") or o.get("Key")) not in to_remove
                    ]
                    self.rebuild_folder_cache()
                    self.save_cache_to_disk()
                    self._update_r2_folders_display()

                self.progress_label.configure(text="Ready")
                self.show_toast(f"Deleted folder '{folder_path}/'.", kind="success")

            self.after(0, on_success)

        except Exception as e:
            err = str(e)
            self.after(0, lambda: self.progress_label.configure(text="Failed to delete folder"))
            self.after(0, lambda: self.show_toast(f"Failed to delete folder: {err}", kind="error"))
        finally:
            def reset_delete_button():
                if self.current_r2_path:
                    self.delete_folder_button.configure(state="normal")
                else:
                    self.delete_folder_button.configure(state="disabled")

            self.after(0, reset_delete_button)

    def create_and_enter_folder(self):
        """Create a new folder in R2 at current location and navigate into it."""
        new_folder = self.new_folder_entry.get().strip()

        if not new_folder:
            self.show_toast("Please enter a folder name first.", kind="warning")
            return

        if "/" in new_folder or "\\" in new_folder:
            self.show_toast("Folder name cannot contain / or \\ characters.", kind="error")
            return

        full_path = f"{self.current_r2_path}/{new_folder}" if self.current_r2_path else new_folder

        if full_path in self.r2_folders:
            self.current_r2_path = full_path
            self.new_folder_entry.delete(0, "end")
            self._update_r2_folders_display()
            self.show_toast(f"Opened existing folder '{new_folder}'.", kind="info")
            return

        if not self.s3_client:
            self.show_toast("R2 client not initialized. Check your .env credentials.", kind="error")
            return

        folder_key = f"{full_path}/"
        self.progress_label.configure(text=f"Creating folder '{new_folder}' in R2...")

        def create_folder_thread():
            try:
                self.s3_client.put_object(Bucket=BUCKET_NAME, Key=folder_key, Body=b"")

                def on_success():
                    if self.r2_objects is None:
                        self.r2_objects = []
                    if not any((o.get("key") or o.get("Key")) == folder_key for o in self.r2_objects):
                        self.r2_objects.append({"key": folder_key, "size": 0, "last_modified": None})

                    self.rebuild_folder_cache()
                    self.save_cache_to_disk()

                    self.current_r2_path = full_path
                    self.new_folder_entry.delete(0, "end")
                    self._update_r2_folders_display()
                    self.progress_label.configure(text="Ready")
                    self.show_toast(f"Folder '{new_folder}' created and opened.", kind="success")

                self.after(0, on_success)
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self.progress_label.configure(text="Failed to create folder"))
                self.after(0, lambda: self.show_toast(f"Failed to create folder: {err}", kind="error"))

        threading.Thread(target=create_folder_thread, daemon=True).start()

    # =========================================================================
    # DESTINATION SELECTION
    # =========================================================================

    def set_detail_destination(self, folder_path=None):
        """Set the given R2 path (or current R2 path) as destination for detail images."""
        self.detail_r2_path = self.current_r2_path if folder_path is None else folder_path
        self.detail_dest_set = True
        dest_text = f"{BUCKET_NAME}/{self.detail_r2_path}/" if self.detail_r2_path else f"{BUCKET_NAME}/ (root)"
        self.detail_dest_label.configure(text=dest_text, text_color=PALETTE["detail"])
        self.show_toast(f"Detail destination set to {dest_text}", kind="success")

    def set_thumbnail_destination(self, folder_path=None):
        """Set the given R2 path (or current R2 path) as destination for thumbnail images."""
        self.thumbnail_r2_path = self.current_r2_path if folder_path is None else folder_path
        self.thumbnail_dest_set = True
        dest_text = f"{BUCKET_NAME}/{self.thumbnail_r2_path}/" if self.thumbnail_r2_path else f"{BUCKET_NAME}/ (root)"
        self.thumb_dest_label.configure(text=dest_text, text_color=PALETTE["thumb"])
        self.show_toast(f"Thumbnail destination set to {dest_text}", kind="success")

    # =========================================================================
    # LOCAL FILE SELECTION (DETAIL & THUMBNAIL)
    # =========================================================================

    def select_detail_folder(self):
        """Select folder for detail images."""
        folder = filedialog.askdirectory(title="Select folder with detail images")
        if not folder:
            return
        self.detail_folder_label.configure(text=folder, text_color=PALETTE["muted"])
        self.scan_detail_files(folder)

    def select_detail_files(self):
        """Select individual detail files."""
        files = filedialog.askopenfilenames(
            title="Select detail image files",
            filetypes=[
                ("All Files", "*.*"),
                ("Images", "*.jpg *.jpeg *.png *.webp *.gif *.bmp"),
            ],
        )
        if not files:
            return
        self.detail_folder_label.configure(text=f"{len(files)} file(s) selected", text_color=PALETTE["muted"])
        self.detail_files = [
            {"path": p, "name": os.path.basename(p), "size": os.path.getsize(p)} for p in files
        ]
        self.display_detail_files()

    def scan_detail_files(self, folder):
        """Scan folder for detail files in the background."""
        self.detail_files = []
        self.display_detail_files()
        self.progress_label.configure(text="Scanning detail folder...")

        def worker():
            try:
                found = [
                    {"path": str(fp), "name": fp.name, "size": fp.stat().st_size}
                    for fp in Path(folder).rglob("*")
                    if fp.is_file()
                ]

                def on_done():
                    self.detail_files = found
                    self.display_detail_files()
                    self.progress_label.configure(text="Ready")
                    self.show_toast(f"Found {len(found)} detail file(s).", kind="info")

                self.after(0, on_done)
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self.show_toast(f"Failed to scan detail folder: {err}", kind="error"))

        threading.Thread(target=worker, daemon=True).start()

    def display_detail_files(self):
        """Display detail files in an open checklist."""
        self._render_file_checklist(
            container=self.detail_file_list_frame,
            files=self.detail_files,
            checkbox_map=self.detail_checkboxes,
            accent_key="detail",
            on_count_change=self.update_detail_file_count,
        )
        self.update_detail_file_count()

    def select_all_detail_files(self):
        for var in self.detail_checkboxes.values():
            var.set(True)
        self.update_detail_file_count()

    def deselect_all_detail_files(self):
        for var in self.detail_checkboxes.values():
            var.set(False)
        self.update_detail_file_count()

    def update_detail_file_count(self):
        selected = sum(1 for var in self.detail_checkboxes.values() if var.get())
        total = len(self.detail_checkboxes)
        active = selected > 0
        self.detail_file_count_label.configure(
            text=f"{selected} of {total}",
            text_color=PALETTE["detail"] if active else PALETTE["text"],
            fg_color=PALETTE["detail_soft"] if active else PALETTE["neutral_soft"],
        )

    def select_thumbnail_folder(self):
        """Select folder for thumbnail images."""
        folder = filedialog.askdirectory(title="Select folder with thumbnail images")
        if not folder:
            return
        self.thumb_folder_label.configure(text=folder, text_color=PALETTE["muted"])
        self.scan_thumbnail_files(folder)

    def select_thumbnail_files(self):
        """Select individual thumbnail files."""
        files = filedialog.askopenfilenames(
            title="Select thumbnail image files",
            filetypes=[
                ("All Files", "*.*"),
                ("Images", "*.jpg *.jpeg *.png *.webp *.gif *.bmp"),
            ],
        )
        if not files:
            return
        self.thumb_folder_label.configure(text=f"{len(files)} file(s) selected", text_color=PALETTE["muted"])
        self.thumbnail_files = [
            {"path": p, "name": os.path.basename(p), "size": os.path.getsize(p)} for p in files
        ]
        self.display_thumbnail_files()

    def scan_thumbnail_files(self, folder):
        """Scan folder for thumbnail files in the background."""
        self.thumbnail_files = []
        self.display_thumbnail_files()
        self.progress_label.configure(text="Scanning thumbnail folder...")

        def worker():
            try:
                found = [
                    {"path": str(fp), "name": fp.name, "size": fp.stat().st_size}
                    for fp in Path(folder).rglob("*")
                    if fp.is_file()
                ]

                def on_done():
                    self.thumbnail_files = found
                    self.display_thumbnail_files()
                    self.progress_label.configure(text="Ready")
                    self.show_toast(f"Found {len(found)} thumbnail file(s).", kind="info")

                self.after(0, on_done)
            except Exception as e:
                err = str(e)
                self.after(0, lambda: self.show_toast(f"Failed to scan thumbnail folder: {err}", kind="error"))

        threading.Thread(target=worker, daemon=True).start()

    def display_thumbnail_files(self):
        """Display thumbnail files in an open checklist."""
        self._render_file_checklist(
            container=self.thumb_file_list_frame,
            files=self.thumbnail_files,
            checkbox_map=self.thumbnail_checkboxes,
            accent_key="thumb",
            on_count_change=self.update_thumbnail_file_count,
        )
        self.update_thumbnail_file_count()

    def select_all_thumbnail_files(self):
        for var in self.thumbnail_checkboxes.values():
            var.set(True)
        self.update_thumbnail_file_count()

    def deselect_all_thumbnail_files(self):
        for var in self.thumbnail_checkboxes.values():
            var.set(False)
        self.update_thumbnail_file_count()

    def update_thumbnail_file_count(self):
        selected = sum(1 for var in self.thumbnail_checkboxes.values() if var.get())
        total = len(self.thumbnail_checkboxes)
        active = selected > 0
        self.thumb_file_count_label.configure(
            text=f"{selected} of {total}",
            text_color=PALETTE["thumb"] if active else PALETTE["text"],
            fg_color=PALETTE["thumb_soft"] if active else PALETTE["neutral_soft"],
        )

    def _render_file_checklist(self, container, files, checkbox_map, accent_key, on_count_change):
        """Render checklist rows in small chunks so large lists do not freeze the UI."""
        for widget in container.winfo_children():
            widget.destroy()
        checkbox_map.clear()

        token = self._render_tokens.get(container, 0) + 1
        self._render_tokens[container] = token

        if not files:
            ctk.CTkLabel(
                container,
                text="No files yet. Add a folder or files to begin.",
                font=UIFonts.body(),
                text_color=PALETTE["muted"],
            ).pack(pady=32, padx=8)
            return

        files.sort(key=lambda x: natural_sort_key(x["name"]))
        chunk_size = 40
        next_index = [0]

        def render_chunk():
            if self._render_tokens.get(container) != token or not container.winfo_exists():
                return

            start = next_index[0]
            end = min(start + chunk_size, len(files))

            for i in range(start, end):
                file_info = files[i]
                row = ctk.CTkFrame(container, fg_color="transparent", corner_radius=6)
                row.pack(fill="x", pady=1)
                tk.Frame.configure(row, takefocus=1)

                var = ctk.BooleanVar(value=True)
                checkbox_map[i] = var

                checkbox = ctk.CTkCheckBox(
                    row,
                    text="",
                    variable=var,
                    width=22,
                    fg_color=PALETTE[accent_key],
                    border_color=PALETTE["border"],
                    command=on_count_change,
                )
                checkbox.pack(side="left", padx=(6, 8), pady=6)

                name_lbl = ctk.CTkLabel(
                    row,
                    text=file_info["name"],
                    font=UIFonts.mono(14),
                    text_color=PALETTE["text"],
                    anchor="w",
                )
                name_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))

                size_lbl = ctk.CTkLabel(
                    row,
                    text=self.format_size(file_info["size"]),
                    font=UIFonts.caption(),
                    text_color=PALETTE["muted"],
                    anchor="e",
                )
                size_lbl.pack(side="right", padx=(0, 8))

                make_divider(container).pack(fill="x", padx=4)

                def toggle_row(_event=None, v=var):
                    v.set(not v.get())
                    on_count_change()
                    return "break"

                row.bind(
                    "<FocusIn>",
                    lambda _e, r=row: r.configure(
                        fg_color=PALETTE["hover"], border_width=1, border_color=PALETTE[accent_key]
                    ),
                )
                row.bind(
                    "<FocusOut>",
                    lambda _e, r=row: r.configure(fg_color="transparent", border_width=0),
                )
                row.bind("<space>", toggle_row)
                row.bind("<Return>", toggle_row)
                name_lbl.bind("<Button-1>", toggle_row)
                size_lbl.bind("<Button-1>", toggle_row)

            next_index[0] = end
            on_count_change()
            if end < len(files):
                self.after(1, render_chunk)

        self.after(0, render_chunk)

    # =========================================================================
    # SEARCH & DELETE FILES (CORE R2 LOGIC)
    # =========================================================================

    def _render_search_empty_state(self):
        for widget in self.search_results_frame.winfo_children():
            widget.destroy()
        ctk.CTkLabel(
            self.search_results_frame,
            text="No search yet. Enter a filename and select Search.",
            font=UIFonts.body(),
            text_color=PALETTE["muted"],
        ).pack(pady=24)

    def search_files(self):
        """Search for files in R2 bucket."""
        search_term = self.search_entry.get().strip()
        if not search_term:
            self.show_toast("Please enter a filename to search.", kind="warning")
            return

        if self.r2_objects:
            self.search_count_label.configure(
                text=f"Searching cached files for '{search_term}'...",
                text_color=PALETTE["muted"],
            )
            threading.Thread(target=self._search_in_cache, args=(search_term,), daemon=True).start()
            return

        if not self.s3_client:
            self.show_toast("R2 client not initialized. Check your .env credentials.", kind="error")
            return

        self.search_count_label.configure(
            text=f"Searching live R2 bucket for '{search_term}'...",
            text_color=PALETTE["muted"],
        )
        threading.Thread(target=self._perform_search, args=(search_term,), daemon=True).start()

    def _search_in_cache(self, search_term):
        """Search using the locally cached object list."""
        try:
            self.search_results = []
            search_lower = search_term.lower()

            for obj in self.r2_objects:
                key = obj.get("key") or obj.get("Key")
                if not key or key.endswith("/"):
                    continue
                filename = os.path.basename(key)
                if search_lower in filename.lower():
                    self.search_results.append(
                        {
                            "key": key,
                            "filename": filename,
                            "size": obj.get("size", 0),
                            "last_modified": obj.get("last_modified"),
                        }
                    )

            self.after(0, self._display_search_results)
        except Exception as e:
            err = str(e)
            self.after(0, lambda: self.show_toast(f"Failed to search cache: {err}", kind="error"))
            self.after(0, lambda: self.search_count_label.configure(text="Search failed", text_color=PALETTE["danger"]))

    def _perform_search(self, search_term):
        """Perform live search in background thread."""
        try:
            self.search_results = []
            paginator = self.s3_client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=BUCKET_NAME)
            search_lower = search_term.lower()

            for page in pages:
                for obj in page.get("Contents", []):
                    key = obj["Key"]
                    if key.endswith("/"):
                        continue
                    filename = os.path.basename(key)
                    if search_lower in filename.lower():
                        self.search_results.append(
                            {
                                "key": key,
                                "filename": filename,
                                "size": obj["Size"],
                                "last_modified": obj["LastModified"],
                            }
                        )

            self.after(0, self._display_search_results)
        except Exception as e:
            err = str(e)
            self.after(0, lambda: self.show_toast(f"Failed to search R2: {err}", kind="error"))
            self.after(0, lambda: self.search_count_label.configure(text="Search failed", text_color=PALETTE["danger"]))

    def _display_search_results(self):
        """Display search results as flat rows with hairline dividers."""
        for widget in self.search_results_frame.winfo_children():
            widget.destroy()

        if not self.search_results:
            ctk.CTkLabel(
                self.search_results_frame,
                text=f"No files found matching '{self.search_entry.get().strip()}'.",
                font=UIFonts.body(),
                text_color=PALETTE["muted"],
            ).pack(pady=24)
            self.search_count_label.configure(text="No results found", text_color=PALETTE["thumb"])
            return

        count = len(self.search_results)
        self.search_count_label.configure(
            text=f"Found {count} file{'s' if count != 1 else ''}",
            text_color=PALETTE["success"],
        )

        for result in self.search_results:
            row = ctk.CTkFrame(self.search_results_frame, fg_color="transparent")
            row.pack(fill="x", pady=2)

            info = ctk.CTkFrame(row, fg_color="transparent")
            info.pack(side="left", fill="x", expand=True, padx=4, pady=4)

            ctk.CTkLabel(
                info,
                text=result["filename"],
                font=UIFonts.mono(14, "bold"),
                text_color=PALETTE["text"],
                anchor="w",
            ).pack(anchor="w")

            ctk.CTkLabel(
                info,
                text=f"{result['key']}  ({self.format_size(result['size'])})",
                font=UIFonts.mono(13),
                text_color=PALETTE["muted"],
                anchor="w",
            ).pack(anchor="w")

            make_text_button(
                row,
                text="Delete",
                command=lambda key=result["key"], name=result["filename"]: self.confirm_delete(key, name),
                color_key="danger",
            ).pack(side="right", padx=4)

            make_divider(self.search_results_frame).pack(fill="x")

    def clear_search(self):
        """Clear search results and input."""
        self.search_entry.delete(0, "end")
        self.search_results = []
        self._render_search_empty_state()
        self.search_count_label.configure(
            text="No search yet. Enter a filename and select Search.",
            text_color=PALETTE["muted"],
        )

    def confirm_delete(self, file_key, filename):
        """Show confirmation dialog before deleting a file."""
        message = (
            f"Are you sure you want to delete this file?\n\n"
            f"File: {filename}\n"
            f"Path: {file_key}\n\n"
            "This action cannot be undone."
        )
        if messagebox.askyesno("Confirm delete", message):
            self.delete_file(file_key, filename)

    def delete_file(self, file_key, filename):
        """Delete a file from R2."""
        if not self.s3_client:
            self.show_toast("R2 client not initialized.", kind="error")
            return

        try:
            self.s3_client.delete_object(Bucket=BUCKET_NAME, Key=file_key)

            if self.r2_objects:
                self.r2_objects = [o for o in self.r2_objects if (o.get("key") or o.get("Key")) != file_key]
                self.rebuild_folder_cache()
                self.save_cache_to_disk()
                self.after(0, self._update_r2_folders_display)

            if self.search_entry.get().strip():
                self.search_files()
            else:
                self.clear_search()

            self.show_toast(f"Deleted '{filename}' from R2.", kind="success")
        except Exception as e:
            self.show_toast(f"Failed to delete file: {str(e)}", kind="error")

    # =========================================================================
    # HELPERS, URL GENERATION & BULK UPLOAD POPUP (CORE LOGIC PRESERVED)
    # =========================================================================

    def format_size(self, size_bytes):
        """Format file size in human-readable format."""
        for unit in ["B", "KB", "MB", "GB"]:
            if size_bytes < 1024.0:
                return f"{size_bytes:.1f} {unit}"
            size_bytes /= 1024.0
        return f"{size_bytes:.1f} TB"

    def generate_url_pairs(self, filename, folder_path):
        """Generate Detail and Thumbnail URL pairs based on folder name."""
        if folder_path and folder_path.endswith("_thumb"):
            detail_folder = folder_path[:-6]
            thumbnail_folder = folder_path
        else:
            detail_folder = folder_path if folder_path else ""
            thumbnail_folder = f"{folder_path}_thumb" if folder_path else "_thumb"

        name_parts = os.path.splitext(filename)
        base_name = name_parts[0]
        ext = name_parts[1]

        if base_name.endswith("_thumb"):
            detail_filename = base_name[:-6] + ext
            thumbnail_filename = filename
        else:
            detail_filename = filename
            thumbnail_filename = f"{base_name}_thumb{ext}"

        detail_url = f"{BASE_URL}/{detail_folder}/{detail_filename}" if detail_folder else f"{BASE_URL}/{detail_filename}"
        thumbnail_url = (
            f"{BASE_URL}/{thumbnail_folder}/{thumbnail_filename}" if thumbnail_folder else f"{BASE_URL}/{thumbnail_filename}"
        )

        return {
            "filename": filename,
            "detail_url": detail_url,
            "thumbnail_url": thumbnail_url,
        }

    def paste_from_clipboard(self, entry_widget):
        """Paste text from clipboard into entry widget."""
        try:
            clipboard_text = self.clipboard_get()
            entry_widget.delete(0, "end")
            entry_widget.insert(0, clipboard_text.strip())
        except Exception:
            self.show_toast("Clipboard is empty or unavailable.", kind="warning")

    def show_url_results(self, url_data):
        """Display URL results in a tabular format with editable Base Link fields."""
        def extract_number(filename):
            numbers = re.findall(r"\d+", filename)
            return int(numbers[0]) if numbers else 0

        sorted_url_data = sorted(url_data, key=lambda x: extract_number(x["filename"]))

        popup = ctk.CTkToplevel(self)
        popup.title("COC base bulk upload form")
        popup.geometry("1220x720")
        popup.configure(fg_color=PALETTE["bg"])
        popup.transient(self)
        popup.grab_set()

        header = ctk.CTkFrame(popup, fg_color="transparent")
        header.pack(fill="x", padx=24, pady=(20, 12))

        ctk.CTkLabel(
            header,
            text="COC base bulk upload form",
            font=UIFonts.heading(),
            text_color=PALETTE["text"],
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            header,
            text=f"Total bases: {len(sorted_url_data)} | Fill in Base Link, then export to CSV",
            font=UIFonts.body(),
            text_color=PALETTE["muted"],
            anchor="w",
        ).pack(anchor="w", pady=(2, 0))

        main_scroll = ctk.CTkScrollableFrame(popup, fg_color=PALETTE["surface"], corner_radius=12)
        main_scroll.pack(fill="both", expand=True, padx=24, pady=(0, 12))
        main_scroll._parent_canvas.configure(yscrollincrement=40)

        header_row = ctk.CTkFrame(main_scroll, fg_color="transparent")
        header_row.pack(fill="x", padx=12, pady=(12, 4))

        for header_text, width in [
            ("Base", 55),
            ("thumbnailUrl", 300),
            ("fullImageUrl", 300),
            ("baseLink", 300),
            ("Paste", 70),
        ]:
            ctk.CTkLabel(
                header_row,
                text=header_text,
                font=UIFonts.body("bold"),
                width=width,
                anchor="w",
                text_color=PALETTE["text"],
            ).pack(side="left", padx=4)

        make_divider(main_scroll).pack(fill="x", padx=12, pady=(0, 4))

        entry_widgets = []
        for i, data in enumerate(sorted_url_data, 1):
            row_frame = ctk.CTkFrame(main_scroll, fg_color="transparent")
            row_frame.pack(fill="x", padx=12, pady=3)

            ctk.CTkLabel(
                row_frame,
                text=str(i),
                font=UIFonts.body("bold"),
                width=55,
                anchor="w",
                text_color=PALETTE["success"],
            ).pack(side="left", padx=4)

            thumb_entry = ctk.CTkEntry(
                row_frame,
                width=300,
                font=UIFonts.mono(13),
                height=34,
                fg_color=PALETTE["bg"],
                border_color=PALETTE["border"],
                text_color=PALETTE["text"],
            )
            thumb_entry.insert(0, data["thumbnail_url"])
            thumb_entry.configure(state="readonly")
            thumb_entry.pack(side="left", padx=4)

            detail_entry = ctk.CTkEntry(
                row_frame,
                width=300,
                font=UIFonts.mono(13),
                height=34,
                fg_color=PALETTE["bg"],
                border_color=PALETTE["border"],
                text_color=PALETTE["text"],
            )
            detail_entry.insert(0, data["detail_url"])
            detail_entry.configure(state="readonly")
            detail_entry.pack(side="left", padx=4)

            baselink_entry = ctk.CTkEntry(
                row_frame,
                placeholder_text="https://link.clashofclans.com/...",
                width=300,
                font=UIFonts.mono(13),
                height=34,
                fg_color=PALETTE["bg"],
                border_color=PALETTE["border"],
                text_color=PALETTE["text"],
            )
            baselink_entry.pack(side="left", padx=4)

            make_text_button(
                row_frame,
                "Paste",
                lambda entry=baselink_entry: self.paste_from_clipboard(entry),
                color_key="detail",
                width=70,
            ).pack(side="left", padx=4)

            entry_widgets.append(
                {
                    "serial": i,
                    "thumbnail": thumb_entry,
                    "detail": detail_entry,
                    "baselink": baselink_entry,
                }
            )

        button_frame = ctk.CTkFrame(popup, fg_color="transparent")
        button_frame.pack(fill="x", padx=24, pady=(0, 20))

        ctk.CTkButton(
            button_frame,
            text="Export CSV",
            command=lambda: self.export_table_to_csv(entry_widgets, popup),
            height=40,
            width=140,
            font=UIFonts.button(),
            corner_radius=10,
            fg_color=PALETTE["success"],
            hover_color=PALETTE["success_hover"],
            text_color=PALETTE["success_on_fill"],
        ).pack(side="left", padx=(0, 8))

        make_text_button(
            button_frame,
            "Import .sanjog",
            lambda: self.import_from_sanjog(entry_widgets, popup),
            color_key="thumb",
        ).pack(side="left", padx=(0, 8))

        make_text_button(
            button_frame,
            "Validate",
            lambda: self.validate_all_entries(entry_widgets),
            color_key="detail",
        ).pack(side="left")

        make_text_button(button_frame, "Close", popup.destroy, color_key="muted").pack(side="right")

    def validate_all_entries(self, entry_widgets):
        """Validate all Base Link entries."""
        empty_baselinks = []
        invalid_baselinks = []

        for entry in entry_widgets:
            serial = entry["serial"]
            baselink = entry["baselink"].get().strip()
            if not baselink:
                empty_baselinks.append(serial)
            elif not baselink.startswith("https://link.clashofclans.com/"):
                invalid_baselinks.append(serial)

        issues = []
        if empty_baselinks:
            issues.append(f"Empty Base Links in rows: {', '.join(map(str, empty_baselinks))}")
        if invalid_baselinks:
            issues.append(
                f"Invalid Base Links (must start with https://link.clashofclans.com/) in rows: {', '.join(map(str, invalid_baselinks))}"
            )

        if issues:
            messagebox.showwarning("Validation issues", "\n\n".join(issues))
        else:
            messagebox.showinfo("Validation success", "All entries are valid. You can now export to CSV.")

    def import_from_sanjog(self, entry_widgets, parent_window):
        """Import base links from .sanjog file and auto-fill the Base Link column."""
        try:
            file_path = filedialog.askopenfilename(
                title="Select .sanjog file to import",
                filetypes=[("Sanjog Files", "*.sanjog"), ("All Files", "*.*")],
                parent=parent_window,
            )
            if not file_path:
                return

            with open(file_path, "r", encoding="utf-8") as f:
                sanjog_data = json.load(f)

            if "rows" not in sanjog_data:
                messagebox.showerror("Invalid file", "The selected file is not a valid .sanjog file.", parent=parent_window)
                return

            imported_data = {}
            for row in sanjog_data["rows"]:
                row_number = row.get("rowNumber")
                url_string = row.get("url", "")
                base_link = ""

                if "|" in url_string:
                    for part in url_string.split("|"):
                        part = part.strip()
                        if part.startswith("Base:"):
                            base_link = part.replace("Base:", "").strip()
                elif url_string.startswith("http"):
                    base_link = url_string.strip()

                if row_number and base_link:
                    imported_data[row_number] = {"baselink": base_link}

            if not imported_data:
                messagebox.showwarning(
                    "No data found",
                    "No base links found in the .sanjog file.",
                    parent=parent_window,
                )
                return

            overwrite_all = None
            if any(w["baselink"].get().strip() for w in entry_widgets if w["serial"] in imported_data):
                overwrite_all = messagebox.askyesnocancel(
                    "Overwrite existing data?",
                    "Some rows already have base links.\n\n"
                    "Yes = Overwrite all existing values\n"
                    "No = Fill only empty rows\n"
                    "Cancel = Abort import",
                    parent=parent_window,
                )
                if overwrite_all is None:
                    return

            filled_count = 0
            skipped_count = 0

            for widget in entry_widgets:
                serial = widget["serial"]
                if serial in imported_data:
                    baselink_entry = widget["baselink"]
                    current_value = baselink_entry.get().strip()
                    should_fill = (not current_value) or (overwrite_all is True)
                    if not should_fill and overwrite_all is False:
                        skipped_count += 1
                    if should_fill:
                        baselink_entry.delete(0, "end")
                        baselink_entry.insert(0, imported_data[serial]["baselink"])
                        filled_count += 1

            msg = f"Base Links filled: {filled_count}"
            if skipped_count:
                msg += f" | Skipped: {skipped_count}"
            self.show_toast(msg, kind="success")

        except json.JSONDecodeError:
            messagebox.showerror("Invalid file", "The file is not a valid JSON file.", parent=parent_window)
        except Exception as e:
            messagebox.showerror("Import error", f"Failed to import .sanjog file:\n{str(e)}", parent=parent_window)

    def export_table_to_csv(self, entry_widgets, parent_window):
        """Export the table data to CSV file."""
        empty_count = sum(1 for entry in entry_widgets if not entry["baselink"].get().strip())
        if empty_count > 0:
            confirm = messagebox.askyesno(
                "Incomplete data",
                f"{empty_count} row(s) have an empty Base Link field.\n\nDo you want to export anyway?",
                parent=parent_window,
            )
            if not confirm:
                return

        file_path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv"), ("All files", "*.*")],
            initialfile="coc_base_bulk_upload.csv",
            parent=parent_window,
        )
        if not file_path:
            return

        try:
            with open(file_path, "w", newline="", encoding="utf-8") as csvfile:
                writer = csv.writer(csvfile)
                writer.writerow(["thumbnailUrl", "fullImageUrl", "baseLink"])
                for entry in entry_widgets:
                    writer.writerow(
                        [
                            entry["thumbnail"].get(),
                            entry["detail"].get(),
                            entry["baselink"].get().strip(),
                        ]
                    )

            self.show_toast(f"Exported {len(entry_widgets)} rows to CSV.", kind="success")
        except Exception as e:
            messagebox.showerror("Export failed", f"Failed to export CSV:\n\n{str(e)}", parent=parent_window)

    def clear_selection(self):
        """Clear both detail and thumbnail selections and reset progress."""
        self.detail_files = []
        self.detail_checkboxes = {}
        self.detail_folder_label.configure(text="")
        self.display_detail_files()

        self.thumbnail_files = []
        self.thumbnail_checkboxes = {}
        self.thumb_folder_label.configure(text="")
        self.display_thumbnail_files()

        self._set_progress(0.0, "Ready")
        self.show_toast("Cleared selected local files.", kind="info")

    # =========================================================================
    # DUAL UPLOAD EXECUTION (CORE R2 LOGIC)
    # =========================================================================

    def confirm_upload(self):
        """Validate selections and destinations, then start upload."""
        detail_selected = [
            self.detail_files[i] for i, var in self.detail_checkboxes.items() if var.get() and i < len(self.detail_files)
        ]
        thumb_selected = [
            self.thumbnail_files[i]
            for i, var in self.thumbnail_checkboxes.items()
            if var.get() and i < len(self.thumbnail_files)
        ]

        problems = []
        if not detail_selected and not thumb_selected:
            problems.append("Select at least one local file to upload.")
        if not self.detail_dest_set:
            problems.append("Set a Detail destination from the folder list.")
        if not self.thumbnail_dest_set:
            problems.append("Set a Thumbnail destination from the folder list.")

        if problems:
            self.show_toast(" ".join(problems), kind="warning", duration_ms=5000)
            self.progress_label.configure(text="Action needed: " + " ".join(problems))
            return

        if not self.s3_client:
            self.show_toast("R2 client not initialized. Check your .env credentials.", kind="error")
            return

        self.start_dual_upload(detail_selected, thumb_selected)

    def start_dual_upload(self, detail_files, thumb_files):
        """Start the dual upload process in a background thread."""
        total = len(detail_files) + len(thumb_files)
        self.is_uploading = True
        self.upload_button.configure(state="disabled")
        self.cancel_button.configure(state="disabled")
        self._set_progress(0.0, f"Uploading {total} files")

        threading.Thread(
            target=self.upload_dual_files,
            args=(detail_files, thumb_files),
            daemon=True,
        ).start()

    def upload_dual_files(self, detail_files, thumb_files):
        """Upload both detail and thumbnail files to their respective R2 destinations."""
        total_files = len(detail_files) + len(thumb_files)
        uploaded_count = 0
        failed_files = []
        url_data = []
        successfully_uploaded_paths = []

        try:
            for file_info in detail_files:
                try:
                    remote_key = f"{self.detail_r2_path}/{file_info['name']}" if self.detail_r2_path else file_info["name"]
                    self.s3_client.upload_file(file_info["path"], BUCKET_NAME, remote_key)

                    uploaded_count += 1
                    successfully_uploaded_paths.append(file_info["path"])
                    url_data.append(self.generate_url_pairs(file_info["name"], self.detail_r2_path))

                    progress = uploaded_count / total_files
                    self.after(
                        0,
                        lambda p=progress, n=uploaded_count, t=total_files: self._set_progress(
                            p, f"Uploading {n} of {t} files"
                        ),
                    )
                except Exception as e:
                    failed_files.append((file_info["name"], str(e)))

            for file_info in thumb_files:
                try:
                    remote_key = (
                        f"{self.thumbnail_r2_path}/{file_info['name']}" if self.thumbnail_r2_path else file_info["name"]
                    )
                    self.s3_client.upload_file(file_info["path"], BUCKET_NAME, remote_key)

                    uploaded_count += 1
                    successfully_uploaded_paths.append(file_info["path"])

                    progress = uploaded_count / total_files
                    self.after(
                        0,
                        lambda p=progress, n=uploaded_count, t=total_files: self._set_progress(
                            p, f"Uploading {n} of {t} files"
                        ),
                    )
                except Exception as e:
                    failed_files.append((file_info["name"], str(e)))

            if self.r2_objects is not None:
                for file_info in detail_files:
                    key = f"{self.detail_r2_path}/{file_info['name']}" if self.detail_r2_path else file_info["name"]
                    self.r2_objects.append({"key": key, "size": file_info["size"], "last_modified": None})

                for file_info in thumb_files:
                    key = f"{self.thumbnail_r2_path}/{file_info['name']}" if self.thumbnail_r2_path else file_info["name"]
                    self.r2_objects.append({"key": key, "size": file_info["size"], "last_modified": None})

                self.rebuild_folder_cache()
                self.save_cache_to_disk()

            def show_results():
                self.is_uploading = False
                self.upload_button.configure(state="normal")
                self.cancel_button.configure(state="normal")

                if failed_files:
                    self._set_progress(
                        uploaded_count / total_files,
                        f"Uploaded {uploaded_count} files ({len(failed_files)} failed)",
                    )
                    self.show_toast(
                        f"Uploaded {uploaded_count}/{total_files} files ({len(failed_files)} failed).",
                        kind="warning",
                        duration_ms=5000,
                    )
                else:
                    self._set_progress(1.0, f"Uploaded {uploaded_count} files")
                    self.show_toast(f"Uploaded {uploaded_count} files to R2.", kind="success")

                self.remove_dual_uploaded_files(successfully_uploaded_paths)

                if url_data:
                    self.show_url_results(url_data)

            self.after(0, show_results)

        except Exception as e:
            err = str(e)

            def on_error():
                self.is_uploading = False
                self.upload_button.configure(state="normal")
                self.cancel_button.configure(state="normal")
                self._set_progress(0.0, "Upload failed")
                self.show_toast(f"Upload failed: {err}", kind="error", duration_ms=5000)

            self.after(0, on_error)

    def remove_dual_uploaded_files(self, uploaded_paths):
        """Remove successfully uploaded files from both detail and thumbnail lists."""
        uploaded_set = set(uploaded_paths)

        self.detail_files = [f for f in self.detail_files if f["path"] not in uploaded_set]
        if not self.detail_files:
            self.detail_folder_label.configure(text="")
        self.display_detail_files()

        self.thumbnail_files = [f for f in self.thumbnail_files if f["path"] not in uploaded_set]
        if not self.thumbnail_files:
            self.thumb_folder_label.configure(text="")
        self.display_thumbnail_files()


if __name__ == "__main__":
    app = R2Uploader()
    app.mainloop()
