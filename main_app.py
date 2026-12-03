"""
main_app.py — Smart Classroom Attendance & Security System
===========================================================
Tkinter desktop control panel that wraps all four modules.

Layout
──────
┌─────────────────────────────────────────────────────────┐
│  Title bar                                              │
├──────────────────────────┬──────────────────────────────┤
│  LEFT  — Settings pane   │  RIGHT — Action buttons      │
│  • Student ID / Name     │  [1] Register & Capture      │
│  • Cutoff Time           │  [2] Train Model             │
│  • Webhook URL           │  [3] Start Live Attendance   │
│  • Gmail fields          │  [4] Analyze Group Photo     │
│                          │  [5] Open Attendance Sheet   │
├──────────────────────────┴──────────────────────────────┤
│  Status / Log  (scrollable text box)                    │
└─────────────────────────────────────────────────────────┘

Thread safety
─────────────
Every blocking action (webcam capture, training, live attendance)
runs in a background daemon thread.  stdout / stderr from child
modules is captured via a queue-based redirect and periodically
flushed into the log box from the main thread using after().
"""

import os
import sys
import io
import json
import queue
import threading
import subprocess
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from datetime import datetime, timedelta

# ── Project root (folder containing main_app.py) ───────────────────────────
ROOT = os.path.dirname(os.path.abspath(__file__))

# ── File / folder paths ────────────────────────────────────────────────────
CASCADE_PATH    = os.path.join(ROOT, "haarcascade_frontalface_default.xml")
TRAINER_FILE    = os.path.join(ROOT, "Trainer.yml")
STUDENTS_FILE   = os.path.join(ROOT, "students.json")
ATTENDANCE_FILE = os.path.join(ROOT, "attendance.xlsx")
DATASET_DIR     = os.path.join(ROOT, "datasets")
SECRETS_FILE    = os.path.join(ROOT, "secrets.json")

ENABLE_WEBHOOK  = False
ENABLE_EMAIL    = False

# ── Colour palette ─────────────────────────────────────────────────────────
C_BG        = "#1e1e2e"   # dark background
C_PANEL     = "#2a2a3e"   # slightly lighter panel
C_ACCENT    = "#7c3aed"   # purple accent
C_ACCENT2   = "#0ea5e9"   # sky-blue accent
C_SUCCESS   = "#22c55e"   # green
C_WARN      = "#f59e0b"   # amber
C_DANGER    = "#ef4444"   # red
C_TEXT      = "#e2e8f0"   # near-white text
C_SUBTEXT   = "#94a3b8"   # muted text
C_ENTRY_BG  = "#16213e"   # input field bg
C_LOG_BG    = "#0f172a"   # log box bg
C_LOG_FG    = "#a3e635"   # log text (green monochrome)

FONT_TITLE  = ("Segoe UI", 15, "bold")
FONT_HEAD   = ("Segoe UI", 10, "bold")
FONT_BODY   = ("Segoe UI", 9)
FONT_MONO   = ("Consolas", 9)
FONT_BTN    = ("Segoe UI", 10, "bold")


# ═══════════════════════════════════════════════════════════════════════════
#  STDOUT REDIRECT → GUI LOG BOX
# ═══════════════════════════════════════════════════════════════════════════

class _QueueWriter(io.TextIOBase):
    """Writes to a thread-safe queue; the GUI polls and drains it."""
    def __init__(self, q: queue.Queue):
        self._q = q

    def write(self, text: str) -> int:
        if text:
            self._q.put(text)
        return len(text)

    def flush(self):
        pass


# ═══════════════════════════════════════════════════════════════════════════
#  SAFETY HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def _check_files(*paths) -> list:
    """Return list of missing paths."""
    return [p for p in paths if not os.path.exists(p)]


def load_secrets(path: str = SECRETS_FILE) -> tuple[bool, dict]:
    """Load local webhook and email credentials from secrets.json if present."""
    defaults = {
        "webhook_url": "",
        "sender_email": "",
        "sender_password": "",
        "receiver_email": "",
    }
    if not os.path.isfile(path):
        return False, defaults
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            print("[WARNING] secrets.json is malformed (expected a JSON object); using empty defaults.")
            return False, defaults
        return True, {
            key: str(data.get(key, "") or "").strip()
            for key in defaults
        }
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[WARNING] Could not load secrets.json ({exc}); using empty defaults.")
        return False, defaults


# ═══════════════════════════════════════════════════════════════════════════
#  MAIN APPLICATION CLASS
# ═══════════════════════════════════════════════════════════════════════════

class AttendanceApp(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("Smart Classroom Attendance & Security System")
        self.resizable(True, True)
        self.minsize(860, 600)
        self.configure(bg=C_BG)

        # Queue for capturing print() from background threads
        self._log_queue: queue.Queue = queue.Queue()

        # Redirect stdout + stderr into the queue
        self._real_stdout = sys.stdout
        self._real_stderr = sys.stderr
        sys.stdout = _QueueWriter(self._log_queue)
        sys.stderr = _QueueWriter(self._log_queue)

        # Track running background threads (one at a time per action)
        self._active_thread: threading.Thread | None = None

        self._build_ui()
        self._poll_log()   # start the periodic log-drain loop
        self._status_bar_tick()

    # ── UI CONSTRUCTION ────────────────────────────────────────────────────

    def _build_ui(self):
        # ── Title bar ──────────────────────────────────────────────────────
        title_frame = tk.Frame(self, bg=C_ACCENT, pady=6)
        title_frame.pack(fill="x")
        tk.Label(
            title_frame,
            text="🎓  Smart Classroom Attendance & Security System",
            font=FONT_TITLE, fg="white", bg=C_ACCENT
        ).pack(side="left", padx=16)

        # Clock label (top-right)
        self._clock_lbl = tk.Label(
            title_frame, text="", font=FONT_BODY, fg="white", bg=C_ACCENT
        )
        self._clock_lbl.pack(side="right", padx=16)

        # ── Main two-column body ───────────────────────────────────────────
        body = tk.Frame(self, bg=C_BG)
        body.pack(fill="both", expand=True, padx=10, pady=8)
        body.columnconfigure(0, weight=3)
        body.columnconfigure(1, weight=2)
        body.rowconfigure(0, weight=1)

        self._build_settings_pane(body)
        self._build_action_pane(body)

        # ── Log box ───────────────────────────────────────────────────────
        log_frame = tk.LabelFrame(
            self, text=" Status Log ", font=FONT_HEAD,
            bg=C_BG, fg=C_SUBTEXT, bd=1, relief="solid"
        )
        log_frame.pack(fill="both", expand=True, padx=10, pady=(0, 6))

        self._log_box = tk.Text(
            log_frame, height=10, font=FONT_MONO,
            bg=C_LOG_BG, fg=C_LOG_FG, insertbackground=C_LOG_FG,
            wrap="word", state="disabled", relief="flat"
        )
        log_scroll = ttk.Scrollbar(log_frame, command=self._log_box.yview)
        self._log_box.configure(yscrollcommand=log_scroll.set)
        log_scroll.pack(side="right", fill="y")
        self._log_box.pack(fill="both", expand=True, padx=4, pady=4)

        # Colour tags for the log box
        self._log_box.tag_configure("ok",    foreground="#22c55e")
        self._log_box.tag_configure("warn",  foreground="#f59e0b")
        self._log_box.tag_configure("error", foreground="#ef4444")
        self._log_box.tag_configure("info",  foreground="#38bdf8")

        # ── Bottom status bar ─────────────────────────────────────────────
        self._status_var = tk.StringVar(value="Ready")
        status_bar = tk.Label(
            self, textvariable=self._status_var,
            font=FONT_BODY, bg=C_PANEL, fg=C_SUBTEXT,
            anchor="w", padx=8, pady=3
        )
        status_bar.pack(fill="x", side="bottom")

    # ── SETTINGS PANE ─────────────────────────────────────────────────────

    def _build_settings_pane(self, parent):
        pane = tk.LabelFrame(
            parent, text=" ⚙  Settings ", font=FONT_HEAD,
            bg=C_PANEL, fg=C_SUBTEXT, bd=1, relief="solid"
        )
        pane.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=0)
        pane.columnconfigure(1, weight=1)

        row = 0

        def _sep():
            nonlocal row
            tk.Frame(pane, bg=C_BG, height=1).grid(
                row=row, column=0, columnspan=2, sticky="ew", pady=4
            )
            row += 1

        def _section(label):
            nonlocal row
            tk.Label(pane, text=label, font=FONT_HEAD,
                     bg=C_PANEL, fg=C_ACCENT2).grid(
                row=row, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2)
            )
            row += 1

        def _field(label, var, show=""):
            nonlocal row
            tk.Label(pane, text=label, font=FONT_BODY,
                     bg=C_PANEL, fg=C_TEXT).grid(
                row=row, column=0, sticky="w", padx=(14, 6), pady=3
            )
            ent = tk.Entry(pane, textvariable=var, font=FONT_BODY,
                           bg=C_ENTRY_BG, fg=C_TEXT,
                           insertbackground=C_TEXT, relief="flat",
                           highlightthickness=1,
                           highlightcolor=C_ACCENT,
                           highlightbackground=C_PANEL,
                           show=show)
            ent.grid(row=row, column=1, sticky="ew", padx=(0, 10), pady=3)
            row += 1
            return ent

        # ── Student ───────────────────────────────────────────────────────
        _section("👤  Student Registration")
        self.v_student_id   = tk.StringVar()
        self.v_student_name = tk.StringVar()
        _field("Student ID",   self.v_student_id)
        _field("Student Name", self.v_student_name)

        _sep()

        # ── Attendance ────────────────────────────────────────────────────
        _section("🕘  Attendance Settings")
        self.v_cutoff = tk.StringVar(value="09:30")
        _field("Late Cutoff (HH:MM)", self.v_cutoff)

        def _set_now_plus_15():
            val = (datetime.now() + timedelta(minutes=15)).strftime("%H:%M")
            self.v_cutoff.set(val)
            self._log(f"[i] Cutoff updated to {val} (Now + 15m). Live detections will be marked 'Present'.", "ok")

        btn_row = tk.Frame(pane, bg=C_PANEL)
        btn_row.grid(row=row, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 4))
        tk.Button(
            btn_row, text="🕒 Set to Now + 15m (Test 'Present')",
            font=("Segoe UI", 8, "bold"), bg=C_BG, fg=C_ACCENT2, relief="flat",
            activebackground=C_PANEL, activeforeground=C_SUCCESS,
            cursor="hand2", command=_set_now_plus_15
        ).pack(side="left")
        row += 1

        _sep()

        secrets_found, secrets = load_secrets()
        default_wh_on = ENABLE_WEBHOOK if secrets_found else False
        default_em_on = ENABLE_EMAIL if secrets_found else False

        # ── Webhook ───────────────────────────────────────────────────────
        _section("🌐  Google Sheets Webhook  (optional)")
        self.v_webhook_url = tk.StringVar(value=secrets["webhook_url"])
        self.v_webhook_on  = tk.BooleanVar(value=default_wh_on)
        _field("Webhook URL", self.v_webhook_url)
        chk_wh = tk.Checkbutton(
            pane, text="Enable Webhook Logging",
            variable=self.v_webhook_on, font=FONT_BODY,
            bg=C_PANEL, fg=C_TEXT, selectcolor=C_ENTRY_BG,
            activebackground=C_PANEL, activeforeground=C_TEXT
        )
        chk_wh.grid(row=row, column=0, columnspan=2, sticky="w", padx=14)
        row += 1

        _sep()

        # ── Gmail ─────────────────────────────────────────────────────────
        _section("📧  Gmail Alerts  (optional)")
        self.v_email_on   = tk.BooleanVar(value=default_em_on)
        self.v_email_from = tk.StringVar(value=secrets["sender_email"])
        self.v_email_pass = tk.StringVar(value=secrets["sender_password"])
        self.v_email_to   = tk.StringVar(value=secrets["receiver_email"])
        _field("Sender Gmail",    self.v_email_from)
        _field("App Password",    self.v_email_pass, show="●")
        _field("Alert Recipient", self.v_email_to)
        chk_em = tk.Checkbutton(
            pane, text="Enable Gmail Alerts",
            variable=self.v_email_on, font=FONT_BODY,
            bg=C_PANEL, fg=C_TEXT, selectcolor=C_ENTRY_BG,
            activebackground=C_PANEL, activeforeground=C_TEXT
        )
        chk_em.grid(row=row, column=0, columnspan=2, sticky="w", padx=14)
        row += 1

        _sep()

        # ── File status indicators ─────────────────────────────────────────
        _section("📂  File Status")
        self._file_labels: dict = {}
        checks = {
            "haarcascade_frontalface_default.xml": CASCADE_PATH,
            "students.json":   STUDENTS_FILE,
            "Trainer.yml":     TRAINER_FILE,
            "attendance.xlsx": ATTENDANCE_FILE,
        }
        for fname, fpath in checks.items():
            tk.Label(pane, text=fname, font=FONT_BODY,
                     bg=C_PANEL, fg=C_SUBTEXT).grid(
                row=row, column=0, sticky="w", padx=(14, 4), pady=1
            )
            lbl = tk.Label(pane, text="", font=FONT_BODY, bg=C_PANEL)
            lbl.grid(row=row, column=1, sticky="w", pady=1)
            self._file_labels[fpath] = lbl
            row += 1

        self._refresh_file_status()

        # Refresh button
        tk.Button(
            pane, text="↻  Refresh Status", font=FONT_BODY,
            bg=C_PANEL, fg=C_ACCENT2, relief="flat",
            activebackground=C_BG, activeforeground=C_ACCENT2,
            cursor="hand2", command=self._refresh_file_status
        ).grid(row=row, column=0, columnspan=2, pady=6)

    # ── ACTION PANE ───────────────────────────────────────────────────────

    def _build_action_pane(self, parent):
        pane = tk.LabelFrame(
            parent, text=" ▶  Actions ", font=FONT_HEAD,
            bg=C_PANEL, fg=C_SUBTEXT, bd=1, relief="solid"
        )
        pane.grid(row=0, column=1, sticky="nsew", pady=0)
        pane.columnconfigure(0, weight=1)

        def _btn(text, colour, command, description=""):
            frm = tk.Frame(pane, bg=C_PANEL)
            frm.pack(fill="x", padx=12, pady=6)
            tk.Button(
                frm, text=text, font=FONT_BTN,
                bg=colour, fg="white", relief="flat",
                activebackground=colour, activeforeground="white",
                cursor="hand2", padx=10, pady=8,
                command=command
            ).pack(fill="x")
            if description:
                tk.Label(
                    frm, text=description, font=("Segoe UI", 8),
                    bg=C_PANEL, fg=C_SUBTEXT, wraplength=200, justify="left"
                ).pack(anchor="w", padx=4, pady=(0, 2))

        _btn("1 ·  Register & Capture Faces", C_ACCENT,
             self._run_collect,
             "Validates inputs, registers student, opens webcam (200 samples).")

        _btn("2 ·  Train LBPH Model", C_ACCENT2,
             self._run_train,
             "Reads datasets/, trains recogniser, saves Trainer.yml.")

        _btn("3 ·  Start Live Attendance", C_SUCCESS,
             self._run_attendance,
             "Loads model, opens live feed, logs to attendance.xlsx.")

        _btn("4 ·  Analyze Group Photo", C_WARN,
             self._run_group_analyzer,
             "Pick a photo — counts & annotates every detected face.")

        _btn("5 ·  Open Attendance Sheet", "#6366f1",
             self._open_attendance,
             "Opens attendance.xlsx in the default spreadsheet application.")

        # Separator
        tk.Frame(pane, bg=C_BG, height=1).pack(fill="x", padx=12, pady=4)

        # Clear log button
        tk.Button(
            pane, text="🗑  Clear Log", font=FONT_BODY,
            bg=C_BG, fg=C_SUBTEXT, relief="flat",
            activebackground=C_BG, activeforeground=C_TEXT,
            cursor="hand2", command=self._clear_log
        ).pack(fill="x", padx=12, pady=4)

    # ── FILE STATUS INDICATORS ────────────────────────────────────────────

    def _refresh_file_status(self):
        for fpath, lbl in self._file_labels.items():
            if os.path.exists(fpath):
                lbl.configure(text="✔ exists", fg=C_SUCCESS)
            else:
                lbl.configure(text="✘ missing", fg=C_DANGER)

    # ── LOG BOX HELPERS ───────────────────────────────────────────────────

    def _log(self, text: str, tag: str = ""):
        self._log_box.configure(state="normal")
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}]  {text.rstrip()}\n"
        self._log_box.insert("end", line, tag)
        self._log_box.see("end")
        self._log_box.configure(state="disabled")

    def _clear_log(self):
        self._log_box.configure(state="normal")
        self._log_box.delete("1.0", "end")
        self._log_box.configure(state="disabled")

    def _poll_log(self):
        """Drain the queue and append lines to the log box every 100 ms."""
        try:
            while True:
                text = self._log_queue.get_nowait()
                for line in text.splitlines(keepends=True):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    if stripped.startswith("[OK]") or stripped.startswith("[DONE]") or stripped.startswith("[LOG]"):
                        tag = "ok"
                    elif stripped.startswith("[ERROR]") or stripped.startswith("[WEBHOOK ERROR]") or stripped.startswith("[EMAIL ERROR]"):
                        tag = "error"
                    elif stripped.startswith("[WARNING]") or stripped.startswith("[!]"):
                        tag = "warn"
                    else:
                        tag = "info"
                    self._log(stripped, tag)
        except queue.Empty:
            pass
        self.after(100, self._poll_log)

    # ── CLOCK ─────────────────────────────────────────────────────────────

    def _status_bar_tick(self):
        self._clock_lbl.configure(
            text=datetime.now().strftime("%A, %d %b %Y   %H:%M:%S")
        )
        self.after(1000, self._status_bar_tick)

    # ── THREAD GUARD ──────────────────────────────────────────────────────

    def _is_busy(self) -> bool:
        if self._active_thread and self._active_thread.is_alive():
            messagebox.showwarning(
                "Busy",
                "Another operation is already running.\n"
                "Please wait for it to finish (or close the webcam window)."
            )
            return True
        return False

    def _run_in_thread(self, fn, label: str):
        self._status_var.set(f"Running: {label} …")
        self._log(f"▶ Starting: {label}", "info")
        self._refresh_file_status()

        def _wrapper():
            try:
                fn()
            except SystemExit as exc:
                print(f"[ERROR] Operation exited early (code {exc.code}).")
            except Exception as exc:
                print(f"[ERROR] Unexpected error: {exc}")
            finally:
                # Schedule UI updates back on main thread
                self.after(0, self._on_thread_done, label)

        t = threading.Thread(target=_wrapper, daemon=True)
        self._active_thread = t
        t.start()

    def _on_thread_done(self, label: str):
        self._status_var.set(f"Finished: {label}")
        self._log(f"■ Finished: {label}", "ok")
        self._refresh_file_status()

    # ── ACTION 1 — REGISTER & CAPTURE ────────────────────────────────────

    def _run_collect(self):
        if self._is_busy():
            return

        # Validate inputs first (on main thread, before spawning)
        sid_raw  = self.v_student_id.get().strip()
        name_raw = self.v_student_name.get().strip()

        if not sid_raw.isdigit() or int(sid_raw) <= 0:
            messagebox.showerror("Invalid Input",
                                 "Student ID must be a positive integer.")
            return
        cleaned = name_raw.replace(" ", "")
        if not cleaned.isalpha() or not cleaned:
            messagebox.showerror("Invalid Input",
                                 "Student Name must contain only letters "
                                 "(spaces between words are allowed).")
            return

        if not os.path.isfile(CASCADE_PATH):
            messagebox.showerror("Missing File",
                                 f"Haar Cascade not found:\n{CASCADE_PATH}")
            return

        student_id   = int(sid_raw)
        student_name = name_raw.title()

        def _do():
            # Inline the logic (avoids sys.exit() killing the whole process)
            import _collect_runner as _cr
            _cr.run(student_id, student_name)

        # Import the runner lazily to avoid circular issues
        self._run_in_thread(lambda: _collect_inline(student_id, student_name),
                            "Register & Capture Faces")

    # ── ACTION 2 — TRAIN ──────────────────────────────────────────────────

    def _run_train(self):
        if self._is_busy():
            return

        missing = _check_files(CASCADE_PATH, STUDENTS_FILE)
        if os.path.isdir(DATASET_DIR):
            imgs = [f for f in os.listdir(DATASET_DIR)
                    if f.startswith("User.") and f.endswith(".jpg")]
            if not imgs:
                missing.append(f"{DATASET_DIR}/ (no User.*.jpg images)")
        else:
            missing.append(DATASET_DIR)

        if missing:
            messagebox.showerror(
                "Missing Files",
                "The following are required before training:\n\n" +
                "\n".join(f"  • {m}" for m in missing) +
                "\n\nRun 'Register & Capture Faces' first."
            )
            return

        self._run_in_thread(_train_inline, "Train LBPH Model")

    # ── ACTION 3 — LIVE ATTENDANCE ────────────────────────────────────────

    def _run_attendance(self):
        if self._is_busy():
            return

        missing = _check_files(CASCADE_PATH, TRAINER_FILE, STUDENTS_FILE)
        if missing:
            messagebox.showerror(
                "Missing Files",
                "Cannot start attendance — missing required files:\n\n" +
                "\n".join(f"  • {os.path.basename(m)}" for m in missing) +
                "\n\nPlease register students and train the model first."
            )
            return

        # Gather settings from GUI and validate optional alert configs
        cutoff          = self.v_cutoff.get().strip() or "09:30"
        webhook_checked = self.v_webhook_on.get()
        webhook_url     = self.v_webhook_url.get().strip()
        webhook_on      = webhook_checked and bool(webhook_url)
        if webhook_checked and not webhook_url:
            print("[WARNING] Webhook logging is enabled, but Webhook URL is empty. Skipping webhook requests.")

        email_checked = self.v_email_on.get()
        email_from    = self.v_email_from.get().strip()
        email_pass    = self.v_email_pass.get().strip()
        email_to      = self.v_email_to.get().strip()
        email_ready   = bool(email_from and email_pass and email_to)
        email_on      = email_checked and email_ready
        if email_checked and not email_ready:
            print("[WARNING] Gmail alerts are enabled, but Sender Gmail, App Password, or Alert Recipient is empty. Skipping email alerts.")

        def _do():
            _attendance_inline(
                cutoff=cutoff,
                webhook_url=webhook_url,
                webhook_on=webhook_on,
                email_on=email_on,
                email_from=email_from,
                email_pass=email_pass,
                email_to=email_to,
            )

        self._run_in_thread(_do, "Live Attendance")

    # ── ACTION 4 — GROUP ANALYZER ─────────────────────────────────────────

    def _run_group_analyzer(self):
        if self._is_busy():
            return

        if not os.path.isfile(CASCADE_PATH):
            messagebox.showerror("Missing File",
                                 f"Haar Cascade not found:\n{CASCADE_PATH}")
            return

        image_path = filedialog.askopenfilename(
            title="Select Group Photo",
            initialdir=ROOT,
            filetypes=[
                ("Image files", "*.jpg *.jpeg *.png *.bmp *.tiff *.tif"),
                ("All files",   "*.*"),
            ]
        )
        if not image_path:
            self._log("[i] Group photo selection cancelled.", "warn")
            return

        self._run_in_thread(
            lambda: _group_analyzer_inline(image_path),
            "Analyze Group Photo"
        )

    # ── ACTION 5 — OPEN ATTENDANCE SHEET ─────────────────────────────────

    def _open_attendance(self):
        if not os.path.isfile(ATTENDANCE_FILE):
            messagebox.showinfo(
                "Not Found",
                f"attendance.xlsx does not exist yet.\n\n"
                f"Run 'Start Live Attendance' first to generate it."
            )
            return
        try:
            os.startfile(ATTENDANCE_FILE)
            self._log(f"[OK] Opened: {ATTENDANCE_FILE}", "ok")
        except Exception as exc:
            self._log(f"[ERROR] Could not open file: {exc}", "error")

    # ── CLEANUP ───────────────────────────────────────────────────────────

    def destroy(self):
        sys.stdout = self._real_stdout
        sys.stderr = self._real_stderr
        super().destroy()


# ═══════════════════════════════════════════════════════════════════════════
#  INLINE MODULE RUNNERS
#  Each function replicates the core logic from its module so we can:
#    1. Redirect stdout through the queue (already done by the redirect above)
#    2. Avoid sys.exit() killing the whole process
#    3. Inject GUI settings at call-time
# ═══════════════════════════════════════════════════════════════════════════

def _collect_inline(student_id: int, student_name: str):
    """Run Module 1 logic (registration + webcam capture)."""
    import cv2, os, json

    CASCADE = "haarcascade_frontalface_default.xml"
    DATASET = "datasets"
    S_FILE  = "students.json"
    COUNT   = 200

    # --- students.json ---
    if os.path.isfile(S_FILE):
        with open(S_FILE) as f:
            data = json.load(f)
        if not isinstance(data, list):
            data = [""]
        if not data or data[0] != "":
            data.insert(0, "")
    else:
        data = [""]

    while len(data) <= student_id:
        data.append("")

    if data[student_id] and data[student_id] != student_name:
        print(f"[WARNING] ID {student_id} already mapped to "
              f"'{data[student_id]}'. Overwriting with '{student_name}'.")

    data[student_id] = student_name
    with open(S_FILE, "w") as f:
        json.dump(data, f, indent=2)
    print(f"[OK] Registered  ID={student_id}  Name='{student_name}'")

    os.makedirs(DATASET, exist_ok=True)
    print(f"[OK] Dataset directory ready: {DATASET}/")

    # --- webcam capture ---
    cascade = cv2.CascadeClassifier(CASCADE)
    cam     = cv2.VideoCapture(0)
    if not cam.isOpened():
        print("[ERROR] Cannot open webcam.")
        return

    print(f"[INFO] Capturing {COUNT} samples for ID={student_id}. "
          f"Press 's'=snap, 'q'=quit in the camera window.")

    count = 0
    while count < COUNT:
        ret, frame = cam.read()
        if not ret:
            continue

        gray  = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = cascade.detectMultiScale(gray, 1.3, 5, minSize=(60, 60))

        for (x, y, w, h) in faces:
            count += 1
            cv2.imwrite(
                os.path.join(DATASET, f"User.{student_id}.{count}.jpg"),
                gray[y:y + h, x:x + w]
            )
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 200, 0), 2)
            cv2.putText(frame, f"{count}/{COUNT}",
                        (x, y - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2)
            if count >= COUNT:
                break

        cv2.putText(frame, f"ID:{student_id}  {student_name}  {count}/{COUNT}",
                    (10, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (255, 255, 0), 2)
        cv2.putText(frame, "s=snap  q=quit",
                    (10, 56), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (180, 180, 180), 1)
        cv2.imshow("Collecting Faces — close or press q to stop", frame)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('s'):
            cv2.imwrite(os.path.join(DATASET, f"Ref.{student_id}.colour.jpg"), frame)
            cv2.imwrite(os.path.join(DATASET, f"Ref.{student_id}.grey.jpg"),   gray)
            print(f"[OK] Reference snap saved for ID={student_id}")
        elif key == ord('q'):
            break

    cam.release()
    cv2.destroyAllWindows()
    print(f"[DONE] Capture complete — {count} samples saved.")


def _train_inline():
    """Run Module 2 logic (LBPH training)."""
    import cv2, os, json
    import numpy as np

    DATASET = "datasets"
    S_FILE  = "students.json"
    T_FILE  = "Trainer.yml"

    with open(S_FILE) as f:
        students = json.load(f)
    print("[INFO] Registered students:")
    for i, n in enumerate(students):
        if i > 0 and n:
            print(f"       [{i}] {n}")

    face_samples, ids = [], []
    skipped = 0
    for fname in sorted(os.listdir(DATASET)):
        if not (fname.startswith("User.") and fname.lower().endswith(".jpg")):
            skipped += 1
            continue
        parts = fname.split(".")
        if len(parts) != 4:
            skipped += 1
            continue
        try:
            label = int(parts[1])
        except ValueError:
            skipped += 1
            continue
        img = cv2.imread(os.path.join(DATASET, fname), cv2.IMREAD_GRAYSCALE)
        if img is None:
            skipped += 1
            continue
        face_samples.append(img)
        ids.append(label)

    print(f"[INFO] Images loaded: {len(face_samples)}  |  Skipped: {skipped}")
    if not face_samples:
        print("[ERROR] No training images found.")
        return

    recognizer = cv2.face.LBPHFaceRecognizer_create()
    print("[INFO] Training …")
    recognizer.train(face_samples, np.array(ids, dtype=np.int32))
    recognizer.write(T_FILE)
    print(f"[OK] Trainer.yml saved.")

    check = cv2.face.LBPHFaceRecognizer_create()
    check.read(T_FILE)
    print(f"[OK] Model verified — radius={check.getRadius()}, "
          f"neighbors={check.getNeighbors()}")
    print("[DONE] Training complete.")


def _attendance_inline(*, cutoff, webhook_url, webhook_on,
                       email_on, email_from, email_pass, email_to):
    """Run Module 3 logic with GUI-supplied settings."""
    import cv2, os, json, time, threading, openpyxl, smtplib, requests
    from datetime import datetime, timedelta
    from email.message import EmailMessage

    CASCADE   = "haarcascade_frontalface_default.xml"
    TRAINER   = "Trainer.yml"
    S_FILE    = "students.json"
    ATT_FILE  = "attendance.xlsx"
    CONF_THR  = 50
    MIN_GAP   = 5

    with open(S_FILE) as f:
        students = json.load(f)

    recognizer = cv2.face.LBPHFaceRecognizer_create()
    recognizer.read(TRAINER)
    cascade    = cv2.CascadeClassifier(CASCADE)

    cam = cv2.VideoCapture(0)
    cam.set(cv2.CAP_PROP_FRAME_WIDTH,  640)
    cam.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    if not cam.isOpened():
        print("[ERROR] Cannot open webcam.")
        return

    print(f"[INFO] Attendance started. Cutoff={cutoff}  "
          f"Webhook={'ON' if webhook_on else 'OFF'}  "
          f"Email={'ON' if email_on else 'OFF'}")
    print("       Press 'q' in the camera window to stop.")

    # Helpers
    def _name(label, conf):
        if conf < CONF_THR and 0 < label < len(students) and students[label]:
            return students[label]
        return "Unknown"

    def _status(name, now_dt=None):
        if now_dt is None:
            now_dt = datetime.now()
        s = str(cutoff).strip()
        cutoff_time = None
        for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p", "%I %p"):
            try:
                cutoff_time = datetime.strptime(s, fmt).time()
                break
            except ValueError:
                pass
        if cutoff_time is None:
            cutoff_time = datetime.strptime("09:30", "%H:%M").time()

        cutoff_dt = now_dt.replace(
            hour=cutoff_time.hour,
            minute=cutoff_time.minute,
            second=cutoff_time.second,
            microsecond=0,
        )

        if now_dt <= cutoff_dt:
            return "Present"

        diff = now_dt - cutoff_dt
        total_secs = int(diff.total_seconds())
        mins, secs = divmod(total_secs, 60)
        hrs, mins = divmod(mins, 60)

        if hrs > 0:
            late_str = f"{hrs}h {mins:02d}m"
        elif mins > 0:
            late_str = f"{mins}m {secs:02d}s"
        else:
            late_str = f"{secs}s"

        return f"Late (+{late_str})"

    # Excel
    HEADERS = ["Name", "Date", "Time", "Status"]
    def _log_excel(name):
        if os.path.isfile(ATT_FILE):
            wb = openpyxl.load_workbook(ATT_FILE)
            ws = wb.active
            if ws.max_row == 0 or ws.cell(1, 1).value != "Name":
                ws.insert_rows(1)
                for c, h in enumerate(HEADERS, 1):
                    ws.cell(1, c).value = h
        else:
            wb = openpyxl.Workbook()
            ws = wb.active
            ws.title = "Attendance"
            ws.append(HEADERS)
        now = datetime.now()
        status_val = _status(name, now)
        ws.append([name, now.strftime("%Y-%m-%d"),
                   now.strftime("%H:%M:%S"), status_val])

        # Auto-fit columns so date and status never clip in Excel
        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col)
            col_letter = openpyxl.utils.get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(max_len + 3, 14)

        try:
            wb.save(ATT_FILE)
        except PermissionError:
            print(
                f"[WARNING] attendance.xlsx is open in another program. "
                f"Could not save entry for '{name}'. Close the file and retry."
            )

    # Webhook
    _wh_last: dict = {}
    _wh_warned = [False]
    def _webhook(name, event):
        if not webhook_on:
            return
        if not webhook_url:
            if not _wh_warned[0]:
                print("[WARNING] Webhook logging is enabled, but Webhook URL is empty. Skipping webhook requests.")
                _wh_warned[0] = True
            return
        if time.time() - _wh_last.get(name, 0) < MIN_GAP:
            return
        _wh_last[name] = time.time()
        def _go():
            try:
                r = requests.post(webhook_url, json={
                    "name": name, "event": event,
                    "date": datetime.now().strftime("%Y-%m-%d"),
                    "time": datetime.now().strftime("%H:%M:%S"),
                }, timeout=8)
                print(f"[WEBHOOK] {event} → {name}  HTTP {r.status_code}")
            except Exception as e:
                print(f"[WEBHOOK ERROR] {e}")
        threading.Thread(target=_go, daemon=True).start()

    # Email
    _em_last = [0.0]
    _em_warned = [False]
    def _email_alert():
        if not email_on:
            return
        if not (email_from and email_pass and email_to):
            if not _em_warned[0]:
                print("[WARNING] Gmail alerts are enabled, but email credentials are empty. Skipping email alerts.")
                _em_warned[0] = True
            return
        if time.time() - _em_last[0] < 60:
            return
        _em_last[0] = time.time()
        def _go():
            try:
                msg = EmailMessage()
                msg["Subject"] = "⚠️ Unknown Face Detected"
                msg["From"]    = email_from
                msg["To"]      = email_to
                msg.set_content(
                    f"Unknown face detected.\n"
                    f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
                )
                with smtplib.SMTP("smtp.gmail.com", 587) as s:
                    s.starttls()
                    s.login(email_from, email_pass)
                    s.send_message(msg)
                print("[EMAIL] Unknown-face alert sent.")
            except Exception as e:
                print(f"[EMAIL ERROR] {e}")
        threading.Thread(target=_go, daemon=True).start()

    session_logged: set = set()
    event_mode          = "Entry"

    while True:
        ret, frame = cam.read()
        if not ret:
            continue

        frame = cv2.resize(frame, (640, 480))
        gray  = cv2.equalizeHist(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY))
        faces = cascade.detectMultiScale(gray, 1.2, 5, minSize=(60, 60))

        for (x, y, w, h) in faces:
            label, conf = recognizer.predict(gray[y:y + h, x:x + w])
            name   = _name(label, conf)
            known  = name != "Unknown"
            colour = (0, 200, 0) if known else (0, 0, 220)
            ltext  = f"{name} ({conf:.0f})"   # always show score for calibration

            cv2.rectangle(frame, (x, y), (x + w, y + h), colour, 2)
            (tw, th), _ = cv2.getTextSize(ltext, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
            cv2.rectangle(frame, (x, y - th - 8), (x + tw + 6, y), colour, -1)
            cv2.putText(frame, ltext, (x + 3, y - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)

            if known:
                if name not in session_logged:
                    _log_excel(name)
                    session_logged.add(name)
                    print(f"[LOG] {name}  {_status(name)}")
                _webhook(name, event_mode)
            else:
                _email_alert()

        # HUD
        now = datetime.now()
        cv2.rectangle(frame, (0, 0), (640, 70), (20, 20, 20), -1)
        cv2.putText(frame, f"Date: {now.strftime('%Y-%m-%d')}",
                    (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 230, 255), 1)
        cv2.putText(frame, f"Time: {now.strftime('%H:%M:%S')}",
                    (10, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (200, 230, 255), 1)
        cv2.putText(frame, f"Faces: {len(faces)}  Cutoff: {cutoff}",
                    (380, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (100, 255, 100), 1)
        cv2.putText(frame, f"Mode: {event_mode}",
                    (380, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (100, 200, 255), 1)
        cv2.putText(frame, "'q' quit   'e' Entry/Exit",
                    (10, 474), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (160, 160, 160), 1)

        cv2.imshow("Attendance — q=quit  e=Entry/Exit", frame)
        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('e'):
            event_mode = "Exit" if event_mode == "Entry" else "Entry"
            print(f"[INFO] Mode → {event_mode}")

    cam.release()
    cv2.destroyAllWindows()
    print(f"[DONE] Session ended. Logged: {', '.join(sorted(session_logged)) or 'none'}")


def _group_analyzer_inline(image_path: str):
    """Run Module 4 logic on the given image."""
    import cv2, os

    CASCADE     = "haarcascade_frontalface_default.xml"
    BOX_COL     = (0, 215, 255)
    TAG_COL     = (0, 140, 180)
    NUM_COL     = (255, 255, 255)

    img = cv2.imread(image_path)
    if img is None:
        print(f"[ERROR] Cannot read image: {image_path}")
        return

    h_px, w_px = img.shape[:2]
    print(f"[INFO] Image: {os.path.basename(image_path)}  ({w_px}×{h_px})")

    gray    = cv2.equalizeHist(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY))
    cascade = cv2.CascadeClassifier(CASCADE)
    raw     = cascade.detectMultiScale(
        gray, scaleFactor=1.1, minNeighbors=4,
        minSize=(30, 30), flags=cv2.CASCADE_SCALE_IMAGE
    )
    faces   = sorted(raw.tolist(), key=lambda f: (f[1] // 80, f[0])) \
              if len(raw) > 0 else []

    print(f"[INFO] Faces detected: {len(faces)}")

    annotated = img.copy()
    for idx, (x, y, w, h) in enumerate(faces, 1):
        cv2.rectangle(annotated, (x, y), (x + w, y + h), BOX_COL, 2)
        label   = str(idx)
        fscale  = max(0.5, min(1.0, w / 120))
        (tw, th), bl = cv2.getTextSize(label, cv2.FONT_HERSHEY_DUPLEX, fscale, 1)
        y1 = max(0, y - th - bl - 6)
        cv2.rectangle(annotated, (x, y1), (x + tw + 10, y), TAG_COL, -1)
        cv2.putText(annotated, label, (x + 5, y - bl - 2),
                    cv2.FONT_HERSHEY_DUPLEX, fscale, NUM_COL, 1, cv2.LINE_AA)

    # Bottom banner
    banner = f"Total Faces: {len(faces)}"
    (bw, bh), _ = cv2.getTextSize(banner, cv2.FONT_HERSHEY_SIMPLEX, 0.8, 2)
    overlay = annotated.copy()
    cv2.rectangle(overlay, (0, h_px - bh - 20), (w_px, h_px), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.65, annotated, 0.35, 0, annotated)
    cv2.putText(annotated, banner, ((w_px - bw) // 2, h_px - 8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 230, 115), 2, cv2.LINE_AA)

    # Save
    base, _ = os.path.splitext(image_path)
    out_path = base + "_annotated.jpg"
    cv2.imwrite(out_path, annotated, [cv2.IMWRITE_JPEG_QUALITY, 95])
    print(f"[OK] Annotated image saved → {out_path}")

    # Display (scaled to fit screen)
    scale   = min(1280 / w_px, 720 / h_px, 1.0)
    display = cv2.resize(annotated, (int(w_px * scale), int(h_px * scale)),
                         interpolation=cv2.INTER_AREA) if scale < 1.0 else annotated
    cv2.imshow(f"Group Analyzer — {len(faces)} faces  (any key to close)", display)
    cv2.waitKey(0)
    cv2.destroyAllWindows()
    print(f"[DONE] Group analysis complete.")


# ═══════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════

if __name__ == "__main__":
    os.chdir(ROOT)   # always run from the project root
    app = AttendanceApp()
    app.mainloop()
