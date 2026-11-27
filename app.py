import os
import sys
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import ttk, messagebox
from datetime import datetime
from pathlib import Path

import yt_dlp


# ------------------------------------------------------------
# ClipReign Lab - v1.1
# ------------------------------------------------------------

BASE = Path(r"E:\ClipReign")
DOWNLOADS = BASE / "Downloads" / "Raw"
DB_PATH = BASE / "clipreign.db"

BASE.mkdir(parents=True, exist_ok=True)
DOWNLOADS.mkdir(parents=True, exist_ok=True)

tasks = queue.Queue()
events = queue.Queue()
db_lock = threading.Lock()

pause_event = threading.Event()
pause_event.set()  # Downloads start in the unpaused state.
cancel_event = threading.Event()

worker_running = False
worker_lock = threading.Lock()


class RoundedButton(tk.Canvas):
    """A compact pill button with custom rounded artwork and hover feedback."""

    def __init__(self, master, text, command, bg, fg="white",
                 activebackground=None, font=("Segoe UI", 9, "bold"),
                 padx=18, pady=10, cursor="hand2", **kwargs):
        self.label = text
        self.command = command
        self.normal_color = bg
        self.hover_color = activebackground or bg
        self.text_color = fg
        self.font_spec = font
        self.pad_x = padx
        self.pad_y = pady
        self._font = tk.font.Font(font=font) if hasattr(tk, "font") else None
        if self._font is None:
            import tkinter.font as tkfont
            self._font = tkfont.Font(font=font)
        width = self._font.measure(text) + padx * 2
        height = self._font.metrics("linespace") + pady * 2
        super().__init__(
            master, width=width, height=height,
            bg=master.cget("bg"), highlightthickness=0,
            bd=0, cursor=cursor, **kwargs
        )
        self._width = width
        self._height = height
        self._draw(self.normal_color)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_click)

    def _draw(self, color):
        self.delete("all")
        inset = 1
        radius = min(16, self._height // 2)
        x1, y1 = inset, inset
        x2, y2 = self._width - inset, self._height - inset
        points = [
            x1 + radius, y1, x2 - radius, y1,
            x2, y1, x2, y1 + radius,
            x2, y2 - radius, x2, y2,
            x2 - radius, y2, x1 + radius, y2,
            x1, y2, x1, y2 - radius,
            x1, y1 + radius, x1, y1,
        ]
        self.create_polygon(
            points, smooth=True, splinesteps=24,
            fill=color, outline=color, tags="button_shape"
        )
        self.create_text(
            self._width / 2, self._height / 2,
            text=self.label, fill=self.text_color,
            font=self.font_spec, tags="button_label"
        )

    def _on_enter(self, _event):
        self._draw(self.hover_color)

    def _on_leave(self, _event):
        self._draw(self.normal_color)

    def _on_click(self, _event):
        if callable(self.command):
            self.command()


def initialize_database():
    with db_lock:
        connection = sqlite3.connect(DB_PATH)
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS downloads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT NOT NULL,
                creator TEXT,
                campaign TEXT,
                status TEXT,
                date TEXT
            )
            """
        )
        connection.commit()
        connection.close()


class ClipReignApp:
    def __init__(self, root):
        self.root = root
        self.download_records = {}
        self.records_lock = threading.Lock()
        self.root.title("ClipReign Lab | Video Downloader")
        self.root.geometry("1120x800")

        # Resolve bundled assets in both normal Python and PyInstaller builds.
        self.asset_dir = Path(
            getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)
        ) / "assets"

        icon_path = self.asset_dir / "ClipReign.ico"
        if icon_path.exists():
            try:
                self.root.iconbitmap(str(icon_path))
            except tk.TclError:
                pass

        self.logo_image = None
        self.splash_image = None
        self.splash_window = None
        self.root.minsize(900, 680)
        self.root.configure(bg="#100B1C")

        # Royal Purple theme: coordinated surfaces, controls, and progress styling.
        self.style = ttk.Style(self.root)
        self.style.theme_use("clam")
        self.style.configure(
            "ClipReign.TCombobox",
            fieldbackground="#21152F", background="#342044",
            foreground="#F5EDFF", arrowcolor="#C77DFF",
            bordercolor="#70418D", lightcolor="#70418D",
            darkcolor="#21152F", padding=7,
        )
        self.style.map(
            "ClipReign.TCombobox",
            fieldbackground=[("readonly", "#21152F")],
            foreground=[("readonly", "#F5EDFF")],
            selectbackground=[("readonly", "#8142B5")],
            selectforeground=[("readonly", "#FFFFFF")],
        )
        self.style.configure(
            "ClipReign.Horizontal.TProgressbar",
            troughcolor="#21152F", background="#C77DFF",
            bordercolor="#21152F", lightcolor="#C77DFF",
            darkcolor="#8142B5", thickness=12,
        )

        # Keep the main window hidden while the branded startup screen runs.
        self.root.withdraw()
        self.show_startup_splash()
        self.build_ui()
        self.load_history()
        self.process_events()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        # Show the main downloader after the splash animation.
        self.root.after(2200, self.finish_startup_splash)

    def show_startup_splash(self):
        self.splash_window = tk.Toplevel(self.root)
        self.splash_window.overrideredirect(True)
        self.splash_window.configure(bg="#100817")
        self.splash_window.attributes("-topmost", True)

        splash_path = self.asset_dir / "ClipReign_splash.png"
        if splash_path.exists():
            try:
                self.splash_image = tk.PhotoImage(file=str(splash_path))
                # Reduce the poster to a compact splash-window size.
                factor = max(1, (self.splash_image.width() + 359) // 360)
                if factor > 1:
                    self.splash_image = self.splash_image.subsample(factor, factor)
                tk.Label(
                    self.splash_window,
                    image=self.splash_image,
                    bg="#100817",
                    bd=0,
                ).pack(padx=8, pady=(8, 2))
            except tk.TclError:
                self.splash_image = None

        tk.Label(
            self.splash_window,
            text="INITIALIZING CLIPREIGN LAB",
            font=("Segoe UI", 9, "bold"),
            fg="#d8b5ff",
            bg="#100817",
        ).pack(pady=(5, 4))

        self.splash_progress = ttk.Progressbar(
            self.splash_window, mode="indeterminate", length=260
        )
        self.splash_progress.pack(padx=24, pady=(0, 14))
        self.splash_progress.start(12)

        self.splash_window.update_idletasks()
        width = self.splash_window.winfo_reqwidth()
        height = self.splash_window.winfo_reqheight()
        screen_width = self.splash_window.winfo_screenwidth()
        screen_height = self.splash_window.winfo_screenheight()
        x = max(0, (screen_width - width) // 2)
        y = max(0, (screen_height - height) // 2)
        self.splash_window.geometry(f"{width}x{height}+{x}+{y}")

    def finish_startup_splash(self):
        if self.splash_window is not None:
            try:
                self.splash_progress.stop()
                self.splash_window.destroy()
            except tk.TclError:
                pass
            self.splash_window = None

        self.root.deiconify()
        self.root.lift()

    def update_download_record(self, url, **changes):
        with self.records_lock:
            record = self.download_records.setdefault(url, {"url": url})
            record.update(changes)

    def show_download_details(self, category):
        titles = {
            "active": "Active Downloads",
            "completed": "Completed Downloads",
            "failed": "Failed Downloads",
            "queued": "Queued Downloads",
            "all": "All Downloads",
        }
        window = tk.Toplevel(self.root)
        window.title(titles.get(category, "Downloads"))
        window.geometry("760x430")
        window.configure(bg="#100B1C")
        window.transient(self.root)

        header = tk.Label(
            window, text=titles.get(category, "Downloads"),
            bg="#100B1C", fg="#C77DFF",
            font=("Segoe UI", 16, "bold")
        )
        header.pack(anchor="w", padx=18, pady=(16, 8))

        columns = ("title", "status", "progress", "details")
        listing = ttk.Treeview(window, columns=columns, show="headings")
        for col, label, width in [
            ("title", "VIDEO / URL", 270),
            ("status", "STATUS", 95),
            ("progress", "PROGRESS", 90),
            ("details", "DETAILS / LOCATION / ERROR", 280),
        ]:
            listing.heading(col, text=label)
            listing.column(col, width=width, anchor="w")
        listing.pack(fill="both", expand=True, padx=18, pady=(0, 10))

        with self.records_lock:
            records = [dict(item) for item in self.download_records.values()]

        if category == "queued":
            queued_urls = {item.get("url") for item in list(tasks.queue)}
            records = [r for r in records if r.get("url") in queued_urls and r.get("status") == "Queued"]
        elif category != "all":
            records = [r for r in records if r.get("status", "").lower() == category]
        records.sort(key=lambda r: r.get("updated", ""), reverse=True)

        for record in records:
            title = record.get("title") or record.get("url", "")
            status = record.get("status", "Queued")
            progress = record.get("progress", "")
            details = (
                record.get("path") if status == "Completed"
                else record.get("error") if status == "Failed"
                else record.get("details", "")
            ) or record.get("quality", "")
            listing.insert("", "end", values=(title, status, progress, details))

        if not records:
            listing.insert("", "end", values=("No matching downloads", "", "", ""))

        close_btn = RoundedButton(
            window, text="CLOSE", command=window.destroy,
            bg="#8142B5", activebackground="#A45DDB",
            padx=20, pady=7
        )
        close_btn.pack(anchor="e", padx=18, pady=(0, 14))

    def refresh_dashboard(self):
        with db_lock:
            connection = sqlite3.connect(DB_PATH)
            completed = connection.execute(
                "SELECT COUNT(*) FROM downloads WHERE status = 'Completed'"
            ).fetchone()[0]
            failed = connection.execute(
                "SELECT COUNT(*) FROM downloads WHERE status = 'Failed'"
            ).fetchone()[0]
            connection.close()

        self.completed_value.config(text=str(completed))
        self.failed_value.config(text=str(failed))
        self.queue_value.config(text=str(tasks.qsize()))

    def set_active_count(self, count):
        self.active_value.config(text=str(max(0, count)))

    def clear_history(self):
        if not messagebox.askyesno(
            "Clear download history",
            "Clear all entries from the history list and database?\n\n"
            "Downloaded video files will NOT be deleted."
        ):
            return

        with db_lock:
            connection = sqlite3.connect(DB_PATH)
            connection.execute("DELETE FROM downloads")
            connection.commit()
            connection.close()

        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        self.refresh_dashboard()
        self.status.config(text="Download history cleared. Your video files are safe.")

    def build_ui(self):
        header = tk.Frame(self.root, bg="#100B1C")
        header.pack(fill="x", padx=24, pady=(16, 12))

        # Display the crowned CR brand mark inside the app header.
        logo_path = self.asset_dir / "ClipReign_icon.png"
        if logo_path.exists():
            try:
                self.logo_image = tk.PhotoImage(file=str(logo_path))
                # The source artwork is 512x512; scale it down for the header.
                shrink_by = max(1, self.logo_image.width() // 112)
                if shrink_by > 1:
                    self.logo_image = self.logo_image.subsample(shrink_by, shrink_by)
                tk.Label(
                    header,
                    image=self.logo_image,
                    bg="#100B1C",
                    bd=0,
                ).pack(side="left", padx=(0, 16))
            except tk.TclError:
                self.logo_image = None

        brand_text = tk.Frame(header, bg="#100B1C")
        brand_text.pack(side="left", fill="y", pady=(10, 0))

        tk.Label(
            brand_text,
            text="CLIPREIGN",
            font=("Segoe UI", 25, "bold"),
            fg="#C77DFF",
            bg="#100B1C",
        ).pack(anchor="w")

        tk.Label(
            brand_text,
            text="LAB  /  CAMPAIGN VIDEO DOWNLOADER",
            font=("Segoe UI", 9, "bold"),
            fg="#A99AB8",
            bg="#100B1C",
        ).pack(anchor="w", pady=(2, 0))

        details = tk.Frame(self.root, bg="#21152F", padx=18, pady=14)
        details.pack(fill="x", padx=24, pady=8)

        tk.Label(
            details, text="CREATOR", fg="#D9C9E8", bg="#21152F",
            font=("Segoe UI", 9, "bold")
        ).grid(row=0, column=0, sticky="w")

        self.creator_entry = tk.Entry(
            details, bg="#2B1D3D", fg="white", insertbackground="white",
            relief="flat", font=("Segoe UI", 11)
        )
        self.creator_entry.grid(row=1, column=0, sticky="ew", padx=(0, 12), ipady=9)

        tk.Label(
            details, text="CAMPAIGN", fg="#D9C9E8", bg="#21152F",
            font=("Segoe UI", 9, "bold")
        ).grid(row=0, column=1, sticky="w")

        self.campaign_entry = tk.Entry(
            details, bg="#2B1D3D", fg="white", insertbackground="white",
            relief="flat", font=("Segoe UI", 11)
        )
        self.campaign_entry.grid(row=1, column=1, sticky="ew", ipady=9)

        details.grid_columnconfigure(0, weight=1)
        details.grid_columnconfigure(1, weight=1)

        url_panel = tk.Frame(self.root, bg="#21152F", padx=18, pady=14)
        url_panel.pack(fill="both", padx=24, pady=8)

        quality_row = tk.Frame(url_panel, bg="#21152F")
        quality_row.pack(fill="x", pady=(0, 10))

        tk.Label(
            quality_row, text="VIDEO QUALITY",
            fg="#D9C9E8", bg="#21152F", font=("Segoe UI", 9, "bold")
        ).pack(side="left")

        self.quality_var = tk.StringVar(value="Best available")
        self.quality_combo = ttk.Combobox(
            quality_row,
            textvariable=self.quality_var,
            values=("Best available", "1080p", "720p", "480p"),
            state="readonly",
            width=18,
            style="ClipReign.TCombobox",
        )
        self.quality_combo.pack(side="left", padx=(12, 0))

        tk.Label(
            url_panel, text="VIDEO URLS  (ONE URL PER LINE)",
            fg="#D9C9E8", bg="#21152F", font=("Segoe UI", 9, "bold")
        ).pack(anchor="w", pady=(0, 8))

        self.url_text = tk.Text(
            url_panel, height=7, bg="#2B1D3D", fg="white",
            insertbackground="white", relief="flat",
            font=("Consolas", 10), wrap="word"
        )
        self.url_text.pack(fill="both", expand=True)

        buttons = tk.Frame(self.root, bg="#100B1C")
        buttons.pack(fill="x", padx=24, pady=10)

        self.add_button = RoundedButton(
            buttons, text="＋  ADD TO QUEUE", command=self.add_queue,
            bg="#8142B5", fg="white", activebackground="#A45DDB",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.add_button.pack(side="left", padx=(0, 6))

        self.start_button = RoundedButton(
            buttons, text="⇩  START DOWNLOADS", command=self.start_downloads,
            bg="#6F329F", fg="white", activebackground="#8B45BC",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        )
        self.start_button.pack(side="left", padx=6)

        RoundedButton(
            buttons, text="⌫  CLEAR URLS", command=self.clear_urls,
            bg="#342044", fg="white", activebackground="#49305D",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=6)

        RoundedButton(
            buttons, text="Ⅱ  PAUSE", command=self.pause_download,
            bg="#7956A8", fg="white", activebackground="#906BC1",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=6)

        RoundedButton(
            buttons, text="▶  RESUME", command=self.resume_download,
            bg="#9B5DE5", fg="white", activebackground="#B47BEE",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=6)

        RoundedButton(
            buttons, text="✕  CANCEL", command=self.cancel_download,
            bg="#713A68", fg="white", activebackground="#8E4D82",
            padx=18, pady=10,
            font=("Segoe UI", 9, "bold"), cursor="hand2"
        ).pack(side="left", padx=6)

        status_panel = tk.Frame(self.root, bg="#21152F", padx=18, pady=12)
        status_panel.pack(fill="x", padx=24, pady=8)

        self.status = tk.Label(
            status_panel, text="Ready",
            fg="#C77DFF", bg="#21152F", font=("Segoe UI", 10)
        )
        self.status.pack(anchor="w")

        self.progress = ttk.Progressbar(
            status_panel, mode="determinate", maximum=100,
            style="ClipReign.Horizontal.TProgressbar",
        )
        self.progress.pack(fill="x", pady=(9, 4))

        self.progress_detail = tk.Label(
            status_panel, text="Waiting for downloads",
            fg="#B8A9C8", bg="#21152F", font=("Segoe UI", 8)
        )
        self.progress_detail.pack(anchor="w")

        dashboard = tk.Frame(self.root, bg="#100B1C")
        dashboard.pack(fill="x", padx=24, pady=(8, 2))

        tk.Label(
            dashboard, text="LIVE DOWNLOAD DASHBOARD",
            fg="#D9C9E8", bg="#100B1C",
            font=("Segoe UI", 9, "bold")
        ).pack(anchor="w", pady=(0, 8))

        cards = tk.Frame(dashboard, bg="#100B1C")
        cards.pack(fill="x")

        def make_stat_card(parent, title, accent):
            card = tk.Frame(parent, bg="#21152F", padx=14, pady=10,
                            highlightthickness=1, highlightbackground="#3A2850")
            card.pack(side="left", fill="both", expand=True, padx=(0, 8))
            category = {
                "ACTIVE DOWNLOADS": "active",
                "COMPLETED VIDEOS": "completed",
                "FAILED DOWNLOADS": "failed",
                "IN QUEUE": "queued",
            }[title]
            card.configure(cursor="hand2")
            card.bind("<Button-1>", lambda _e, c=category: self.show_download_details(c))
            label = tk.Label(
                card, text=title + "  ·  VIEW",
                bg="#21152F", fg="#A99AB8",
                font=("Segoe UI", 8, "bold"), cursor="hand2"
            )
            label.pack(anchor="w")
            label.bind("<Button-1>", lambda _e, c=category: self.show_download_details(c))
            value = tk.Label(
                card, text="0", bg="#21152F", fg=accent,
                font=("Segoe UI", 22, "bold")
            )
            value.pack(anchor="w", pady=(2, 0))
            value.configure(cursor="hand2")
            value.bind("<Button-1>", lambda _e, c=category: self.show_download_details(c))
            return value

        self.active_value = make_stat_card(cards, "ACTIVE DOWNLOADS", "#C77DFF")
        self.completed_value = make_stat_card(cards, "COMPLETED VIDEOS", "#8FE0B2")
        self.failed_value = make_stat_card(cards, "FAILED DOWNLOADS", "#F08AA6")
        self.queue_value = make_stat_card(cards, "IN QUEUE", "#D6B4FF")
        RoundedButton(
            dashboard, text="VIEW ALL DOWNLOADS",
            command=lambda: self.show_download_details("all"),
            bg="#713A68", activebackground="#8E4D82",
            padx=16, pady=6, font=("Segoe UI", 8, "bold")
        ).pack(anchor="e", pady=(7, 0))

        history = tk.Frame(self.root, bg="#21152F", padx=12, pady=12)
        history.pack(fill="both", expand=True, padx=24, pady=(8, 20))

        history_header = tk.Frame(history, bg="#21152F")
        history_header.pack(fill="x", pady=(0, 8))
        tk.Label(
            history_header, text="DOWNLOAD HISTORY",
            fg="#D9C9E8", bg="#21152F",
            font=("Segoe UI", 9, "bold")
        ).pack(side="left")

        RoundedButton(
            history_header, text="CLEAR", command=self.clear_history,
            bg="#713A68", activebackground="#8E4D82",
            padx=15, pady=5, font=("Segoe UI", 8, "bold")
        ).pack(side="right")

        columns = ("creator", "campaign", "status", "date")
        self.tree = ttk.Treeview(
            history, columns=columns, show="headings", height=10
        )
        self.tree.heading("creator", text="CREATOR")
        self.tree.heading("campaign", text="CAMPAIGN")
        self.tree.heading("status", text="STATUS")
        self.tree.heading("date", text="DATE")

        self.tree.column("creator", width=180)
        self.tree.column("campaign", width=180)
        self.tree.column("status", width=120)
        self.tree.column("date", width=160)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure(
            "Treeview", background="#25253b", foreground="white",
            fieldbackground="#25253b", rowheight=27, borderwidth=0
        )
        style.configure(
            "Treeview.Heading", background="#343449",
            foreground="white", font=("Segoe UI", 9, "bold")
        )
        style.map("Treeview", background=[("selected", "#6335a0")])

        scrollbar = ttk.Scrollbar(history, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        # Each custom action button draws its own rounded shape and hover state.

    def add_queue(self):
        creator = self.creator_entry.get().strip() or "Unknown Creator"
        campaign = self.campaign_entry.get().strip() or "Unassigned Campaign"
        raw_urls = self.url_text.get("1.0", "end").splitlines()
        urls = [line.strip() for line in raw_urls if line.strip()]

        if not urls:
            messagebox.showwarning("No URLs", "Paste at least one video URL first.")
            return

        added = 0
        quality = self.quality_var.get()
        for url in urls:
            if not url.lower().startswith(("https://", "http://")):
                continue
            item = {"url": url, "creator": creator, "campaign": campaign, "quality": quality}
            tasks.put(item)
            self.update_download_record(
                url, title=url, creator=creator, campaign=campaign,
                quality=quality, status="Queued", updated=datetime.now().isoformat()
            )
            added += 1

        if added == 0:
            messagebox.showwarning("Invalid URLs", "No valid http:// or https:// URLs were found.")
            return

        self.url_text.delete("1.0", "end")
        self.status.config(text=f"Added {added} video(s) to the queue.")
        self.progress_detail.config(text=f"{tasks.qsize()} video(s) waiting")
        self.queue_value.config(text=str(tasks.qsize()))

    def clear_urls(self):
        self.url_text.delete("1.0", "end")

    def start_downloads(self):
        global worker_running

        # Convenience: URLs pasted in the input box can be downloaded directly.
        # Explicitly queued items remain supported for users preparing batches.
        pending_text = self.url_text.get("1.0", "end").strip()
        if pending_text:
            creator = self.creator_entry.get().strip() or "Unknown Creator"
            campaign = self.campaign_entry.get().strip() or "Unassigned Campaign"
            quality = self.quality_var.get()
            urls = [line.strip() for line in pending_text.splitlines() if line.strip()]
            added = 0
            for url in urls:
                if url.lower().startswith(("https://", "http://")):
                    item = {"url": url, "creator": creator, "campaign": campaign, "quality": quality}
                    tasks.put(item)
                    self.update_download_record(
                        url, title=url, creator=creator, campaign=campaign,
                        quality=quality, status="Queued", updated=datetime.now().isoformat()
                    )
                    added += 1

            if added:
                self.url_text.delete("1.0", "end")
                self.queue_value.config(text=str(tasks.qsize()))
                self.status.config(text=f"Starting {added} video(s) directly...")
            else:
                messagebox.showwarning(
                    "Invalid URLs",
                    "Please paste at least one valid http:// or https:// video URL."
                )
                return

        with worker_lock:
            if worker_running:
                self.status.config(text="A download worker is already running.")
                return
            if tasks.empty():
                messagebox.showinfo(
                    "Nothing to download",
                    "Paste a video URL or add videos to the queue first."
                )
                return

            cancel_event.clear()
            pause_event.set()
            worker_running = True

        self.events_put(("progress", (0, "Calculating...", "Calculating...")))
        self.progress.stop()
        self.progress.configure(mode="determinate")
        self.progress["value"] = 0
        self.progress_detail.config(text="Preparing download...")
        self.set_active_count(0)
        self.queue_value.config(text=str(tasks.qsize()))
        thread = threading.Thread(target=self.worker, daemon=True)
        thread.start()
        self.status.config(text="Starting downloads...")

    def pause_download(self):
        if worker_running:
            pause_event.clear()
            self.status.config(text="Pause requested. Waiting for the current transfer checkpoint...")
        else:
            self.status.config(text="No active download to pause.")

    def resume_download(self):
        pause_event.set()
        if worker_running:
            self.status.config(text="Resuming downloads...")
        else:
            self.status.config(text="No active download to resume.")

    def cancel_download(self):
        if worker_running:
            cancel_event.set()
            pause_event.set()
            self.status.config(text="Cancelling current download...")
        else:
            self.status.config(text="No active download to cancel.")


    def worker(self):
        global worker_running

        try:
            while not tasks.empty():
                if cancel_event.is_set():
                    break

                try:
                    item = tasks.get_nowait()
                except queue.Empty:
                    break

                url = item["url"]
                creator = item["creator"]
                campaign = item["campaign"]
                quality = item.get("quality", "Best available")

                output_dir = DOWNLOADS / campaign / creator

                try:
                    output_dir.mkdir(parents=True, exist_ok=True)
                except OSError:
                    output_dir = DOWNLOADS

                self.update_download_record(
                    url, status="Active", progress="0%", details="Starting...",
                    updated=datetime.now().isoformat()
                )
                self.events_put(("active_count", 1))
                self.events_put(("queue_count", tasks.qsize()))
                self.events_put(("status", f"Downloading for {creator}..."))
                self.events_put(("progress", (0, "Calculating...", "Calculating...")))

                def progress_hook(data):
                    # Pause/resume is cooperative and takes effect at a progress callback.
                    while not pause_event.wait(timeout=0.25):
                        if cancel_event.is_set():
                            raise yt_dlp.utils.DownloadError("Cancelled")

                    if cancel_event.is_set():
                        raise yt_dlp.utils.DownloadError("Cancelled")

                    if data.get("status") == "downloading":
                        downloaded = data.get("downloaded_bytes") or 0
                        total = data.get("total_bytes") or data.get("total_bytes_estimate")

                        percent = None
                        if total and total > 0:
                            percent = downloaded / total * 100

                        # Fragment metadata can provide progress when total size is unknown.
                        fragment_count = data.get("fragment_count")
                        fragment_index = data.get("fragment_index")
                        if percent is None and fragment_count and fragment_index is not None:
                            percent = (fragment_index / fragment_count) * 100

                        speed_value = data.get("speed")
                        if speed_value is None:
                            speed = "Calculating..."
                        else:
                            speed = f"{speed_value / (1024 * 1024):.2f} MB/s"

                        eta_value = data.get("eta")
                        if eta_value is None:
                            eta = "Calculating..."
                        else:
                            minutes, seconds = divmod(max(0, int(eta_value)), 60)
                            hours, minutes = divmod(minutes, 60)
                            eta = f"{hours:02}:{minutes:02}:{seconds:02}"

                        self.update_download_record(
                            url, status="Active",
                            progress=(f"{percent:.1f}%" if percent is not None else "Downloading"),
                            details=f"{speed} · ETA {eta}",
                            updated=datetime.now().isoformat()
                        )
                        self.events_put(("progress", (percent, speed, eta)))

                    elif data.get("status") == "finished":
                        self.update_download_record(
                            url, progress="100%", details="Finalizing",
                            path=data.get("filename", ""),
                            updated=datetime.now().isoformat()
                        )
                        self.events_put(("progress", (100, "Finalizing", "Almost done")))
                        self.events_put(("status", "Merging video and audio..."))

                # The selected resolution is a maximum height, not a promise
                # that the source video is available at that exact resolution.
                max_height = {
                    "1080p": 1080,
                    "720p": 720,
                    "480p": 480,
                }.get(quality)

                if max_height is None:
                    format_selector = "bv*+ba/b"
                else:
                    format_selector = (
                        f"bv*[height<={max_height}]+ba/"
                        f"b[height<={max_height}]"
                    )

                options = {
                    "format": format_selector,
                    "outtmpl": str(output_dir / "%(title).180B [%(id)s].%(ext)s"),
                    "merge_output_format": "mp4",
                    "concurrent_fragment_downloads": 8,
                    "noplaylist": True,
                    "windowsfilenames": True,
                    "retries": 3,
                    "fragment_retries": 3,
                    "progress_hooks": [progress_hook],
                    "quiet": True,
                    "no_warnings": True,
                    "continuedl": True,
                    "overwrites": False,
                }

                success = False
                cancelled = False

                for attempt in range(3):
                    try:
                        if cancel_event.is_set():
                            cancelled = True
                            break

                        with yt_dlp.YoutubeDL(options) as downloader:
                            downloader.download([url])

                        success = True
                        break

                    except Exception as error:
                        if cancel_event.is_set():
                            cancelled = True
                            break
                        self.update_download_record(
                            url, error=str(error)[:500], updated=datetime.now().isoformat()
                        )

                        self.events_put((
                            "status",
                            f"Attempt {attempt + 1} failed: {str(error)[:110]}"
                        ))

                if cancel_event.is_set():
                    cancelled = True

                if cancelled:
                    result = "Cancelled"
                elif success:
                    result = "Completed"
                else:
                    result = "Failed"

                self.update_download_record(
                    url,
                    status=("Completed" if success else ("Cancelled" if cancelled else "Failed")),
                    progress=("100%" if success else ("Cancelled" if cancelled else "0%")),
                    path=self.download_records.get(url, {}).get("path", str(output_dir)),
                    updated=datetime.now().isoformat()
                )
                with db_lock:
                    connection = sqlite3.connect(DB_PATH)
                    connection.execute(
                        """
                        INSERT INTO downloads
                        (url, creator, campaign, status, date)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            url,
                            creator,
                            campaign,
                            result,
                            datetime.now().strftime("%Y-%m-%d %H:%M")
                        )
                    )
                    connection.commit()
                    connection.close()

                self.events_put((
                    "history",
                    (
                        creator,
                        campaign,
                        result,
                        datetime.now().strftime("%Y-%m-%d %H:%M")
                    )
                ))

                self.events_put(("status", f"{result}: {creator}"))
                self.events_put(("active_count", 0))
                tasks.task_done()
                self.events_put(("queue_count", tasks.qsize()))

                if cancelled:
                    break

        finally:
            with worker_lock:
                worker_running = False

            # Always leave the progress UI in a clean terminal state.
            # In particular, cancellation must not leave the last percentage
            # (for example 50%) displayed as if the transfer were still active.
            if cancel_event.is_set():
                self.events_put(("progress", (0, "Cancelled", "Stopped")))
                self.events_put(("status", "Download cancelled. Progress reset."))
            else:
                self.events_put(("status", "All queued downloads processed!"))

            self.events_put(("queue_count", tasks.qsize()))



    def events_put(self, event):
        events.put(event)

    def load_history(self):
        with db_lock:
            connection = sqlite3.connect(DB_PATH)
            rows = connection.execute(
                """
                SELECT creator, campaign, status, date
                FROM downloads ORDER BY id DESC LIMIT 100
                """
            ).fetchall()
            connection.close()

        for row in rows:
            self.tree.insert("", "end", values=row)

   
    def process_events(self):
        try:
            while True:
                event_type, payload = events.get_nowait()

                if event_type == "status":
                    self.status.config(text=payload)

                elif event_type == "progress":
                    percent, speed, eta = payload

                    if percent is not None:
                        self.progress.stop()
                        self.progress.configure(mode="determinate")
                        self.progress["value"] = max(0, min(100, percent))
                        progress_text = f"{percent:.1f}%"
                    else:
                        self.progress.configure(mode="indeterminate")
                        self.progress.start(12)
                        progress_text = "Downloading..."

                    self.progress_detail.config(
                        text=f"{progress_text} | Speed: {speed} | ETA: {eta}"
                    )

                elif event_type == "history":
                    self.tree.insert("", 0, values=payload)
                    self.refresh_dashboard()

                elif event_type == "queue_count":
                    self.queue_value.config(text=str(payload))
                    self.progress_detail.config(
                        text=f"{payload} video(s) remaining in queue"
                    )

                elif event_type == "active_count":
                    self.set_active_count(payload)

        except queue.Empty:
            pass

        self.root.after(150, self.process_events)


    def on_close(self):
        if worker_running:
            if not messagebox.askyesno(
                "Download running",
                "A download is active. Cancel it and close the app?"
            ):
                return
            cancel_event.set()
            pause_event.set()
        self.root.destroy()


if __name__ == "__main__":
    initialize_database()
    root = tk.Tk()
    app = ClipReignApp(root)
    root.mainloop()
