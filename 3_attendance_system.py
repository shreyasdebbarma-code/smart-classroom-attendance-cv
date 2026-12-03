"""
Module 3: Live Attendance Recognition, Logging & Alerts
========================================================
Loads Trainer.yml + students.json, runs the webcam at 640×480,
classifies every detected face with LBPH:
  • confidence < 50  → known student  (green box)
  • confidence >= 50 → "Unknown"      (red box)

HUD overlays: live Date, Time, visible face count.

Attendance is written to attendance.xlsx with columns:
  Name | Date | Time | Status
Duplicate-prevention: a name is logged only once per session.
Late-arrival tagging: compares current time to CUTOFF_TIME.

Optional toggles (set to True + fill credentials to activate):
  ENABLE_WEBHOOK  – POST entry/exit events to a Google Apps Script URL.
  ENABLE_EMAIL    – Send a Gmail alert when an Unknown face is detected.

Controls:
  'q'  – quit
  'e'  – toggle Entry / Exit mode for webhook logging
"""

import cv2
import os
import sys
import json
import time
import smtplib
import threading
import requests
import openpyxl
from datetime import datetime
from email.message import EmailMessage

# ═══════════════════════════════════════════════════════════════════════════
#  CONFIGURATION  — edit values in this section only
# ═══════════════════════════════════════════════════════════════════════════

CASCADE_PATH   = "haarcascade_frontalface_default.xml"
TRAINER_FILE   = "Trainer.yml"
STUDENTS_FILE  = "students.json"
ATTENDANCE_FILE = "attendance.xlsx"
SECRETS_FILE   = "secrets.json"

FRAME_WIDTH    = 640
FRAME_HEIGHT   = 480
CONF_THRESHOLD = 50       # < 50 → known; >= 50 → Unknown

# Late-arrival cutoff (24-h HH:MM). Arrivals after this are tagged "Late".
CUTOFF_TIME    = "09:30"

# ── Webhook (Google Apps Script) ───────────────────────────────────────────
ENABLE_WEBHOOK  = False   # set True to activate
MIN_GAP         = 5       # minimum seconds between successive webhook POSTs
                          # for the same student (cooldown)

# ── Gmail alerts for Unknown detections ───────────────────────────────────
ENABLE_EMAIL    = False   # set True to activate
SMTP_HOST       = "smtp.gmail.com"
SMTP_PORT       = 587
EMAIL_COOLDOWN  = 60      # seconds between successive Unknown alerts


def load_secrets(path: str = SECRETS_FILE) -> tuple:
    """Load webhook and email settings from secrets.json if present."""
    defaults = {
        "webhook_url": "",
        "sender_email": "",
        "sender_password": "",
        "receiver_email": "",
    }
    candidate = path
    if not os.path.isfile(candidate):
        fallback = os.path.join(os.path.dirname(os.path.abspath(__file__)), path)
        candidate = fallback if os.path.isfile(fallback) else ""
    if not candidate:
        return False, defaults
    try:
        with open(candidate, "r", encoding="utf-8") as f:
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


_secrets_found, _secrets = load_secrets()
WEBHOOK_URL    = _secrets["webhook_url"]
EMAIL_SENDER   = _secrets["sender_email"]
EMAIL_PASSWORD = _secrets["sender_password"]
EMAIL_RECEIVER = _secrets["receiver_email"]

if not _secrets_found:
    if ENABLE_WEBHOOK:
        print("[WARNING] secrets.json not found — Webhook logging disabled.")
    if ENABLE_EMAIL:
        print("[WARNING] secrets.json not found — Gmail alerts disabled.")
    ENABLE_WEBHOOK = False
    ENABLE_EMAIL   = False

# ═══════════════════════════════════════════════════════════════════════════
#  PRE-FLIGHT
# ═══════════════════════════════════════════════════════════════════════════

def preflight_check():
    missing = []
    for path in (CASCADE_PATH, TRAINER_FILE, STUDENTS_FILE):
        if not os.path.isfile(path):
            missing.append(path)
    if missing:
        for m in missing:
            print(f"[ERROR] Required file not found: {m}")
        print("\n  → Run 1_collect_data.py then 2_train_model.py first.")
        sys.exit(1)
    print("[OK] All required files found.")


# ═══════════════════════════════════════════════════════════════════════════
#  STUDENTS
# ═══════════════════════════════════════════════════════════════════════════

def load_students() -> list:
    with open(STUDENTS_FILE, "r") as f:
        data = json.load(f)
    if not isinstance(data, list) or len(data) < 2:
        print("[ERROR] students.json is empty or malformed.")
        sys.exit(1)
    return data


def label_to_name(students: list, label: int) -> str:
    """Return the student name for a given LBPH label, or 'Unknown'."""
    if 0 < label < len(students) and students[label]:
        return students[label]
    return "Unknown"


# ═══════════════════════════════════════════════════════════════════════════
#  EXCEL ATTENDANCE LOGGING
# ═══════════════════════════════════════════════════════════════════════════

EXCEL_HEADERS = ["Name", "Date", "Time", "Status"]


def _open_or_create_workbook():
    """Return (workbook, sheet). Creates file + headers if absent."""
    if os.path.isfile(ATTENDANCE_FILE):
        wb = openpyxl.load_workbook(ATTENDANCE_FILE)
        ws = wb.active
        # Ensure headers exist in row 1
        if ws.max_row == 0 or ws.cell(1, 1).value != "Name":
            ws.insert_rows(1)
            for col, hdr in enumerate(EXCEL_HEADERS, start=1):
                ws.cell(1, col).value = hdr
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Attendance"
        ws.append(EXCEL_HEADERS)
    return wb, ws


def determine_status(name: str, now: datetime = None, cutoff_str: str = CUTOFF_TIME) -> str:
    """
    Return 'Present' if arrival is on or before cutoff,
    or 'Late (+Xm Ys)' showing the exact late duration.
    Supports HH:MM, HH:MM:SS, and 12-hour AM/PM formats.
    """
    if now is None:
        now = datetime.now()

    s = str(cutoff_str).strip()
    cutoff_time = None
    for fmt in ("%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p", "%I %p"):
        try:
            cutoff_time = datetime.strptime(s, fmt).time()
            break
        except ValueError:
            pass

    if cutoff_time is None:
        cutoff_time = datetime.strptime("09:30", "%H:%M").time()

    cutoff_dt = now.replace(
        hour=cutoff_time.hour,
        minute=cutoff_time.minute,
        second=cutoff_time.second,
        microsecond=0,
    )

    if now <= cutoff_dt:
        return "Present"

    diff = now - cutoff_dt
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


def log_attendance(name: str, session_logged: set) -> bool:
    """
    Write one row for `name` if it hasn't been logged this session.
    Returns True if a new row was written, False if duplicate.
    """
    if name == "Unknown" or name in session_logged:
        return False

    now       = datetime.now()
    date_str  = now.strftime("%Y-%m-%d")
    time_str  = now.strftime("%H:%M:%S")
    status    = determine_status(name, now)

    wb, ws = _open_or_create_workbook()
    ws.append([name, date_str, time_str, status])

    # Auto-fit column widths so date and status never clip in Excel
    for col in ws.columns:
        max_len = max(len(str(cell.value or '')) for cell in col)
        col_letter = openpyxl.utils.get_column_letter(col[0].column)
        ws.column_dimensions[col_letter].width = max(max_len + 3, 14)

    try:
        wb.save(ATTENDANCE_FILE)
    except PermissionError:
        print(
            f"[WARNING] attendance.xlsx is open in another program (e.g. Excel). "
            f"Could not save entry for '{name}'. "
            f"Close the file and retry, or the entry will be lost."
        )
        return False

    session_logged.add(name)
    print(f"[LOG] {name:20s}  {date_str}  {time_str}  {status}")
    return True


# ═══════════════════════════════════════════════════════════════════════════
#  GOOGLE SHEETS WEBHOOK
# ═══════════════════════════════════════════════════════════════════════════

# last_webhook_time[name] = epoch seconds of last successful POST
_last_webhook_time: dict = {}
_warned_empty_webhook: bool = False


def validate_alert_config():
    """Warn clearly if webhook or email alerts are enabled while credentials are empty."""
    global ENABLE_WEBHOOK, ENABLE_EMAIL
    if ENABLE_WEBHOOK and not WEBHOOK_URL:
        print("[WARNING] Webhook logging is enabled, but 'webhook_url' is empty in secrets.json. Skipping webhook requests.")
        ENABLE_WEBHOOK = False
    if ENABLE_EMAIL and not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECEIVER):
        print("[WARNING] Gmail alerts are enabled, but sender/password/receiver credentials are empty in secrets.json. Skipping email alerts.")
        ENABLE_EMAIL = False


def post_webhook(name: str, event_type: str):
    """
    POST a JSON payload to WEBHOOK_URL in a background thread.
    event_type: "Entry" or "Exit"

    Respects MIN_GAP cooldown per student.
    Does nothing if ENABLE_WEBHOOK is False or WEBHOOK_URL is empty.
    """
    global _warned_empty_webhook
    if not ENABLE_WEBHOOK:
        return
    if not WEBHOOK_URL:
        if not _warned_empty_webhook:
            print("[WARNING] Webhook logging is enabled, but WEBHOOK_URL is empty. Skipping webhook POST.")
            _warned_empty_webhook = True
        return

    now = time.time()
    last = _last_webhook_time.get(name, 0)
    if now - last < MIN_GAP:
        return   # still within cooldown window

    _last_webhook_time[name] = now

    def _send():
        payload = {
            "name":  name,
            "event": event_type,
            "date":  datetime.now().strftime("%Y-%m-%d"),
            "time":  datetime.now().strftime("%H:%M:%S"),
        }
        try:
            resp = requests.post(WEBHOOK_URL, json=payload, timeout=8)
            print(f"[WEBHOOK] {event_type} → {name}  HTTP {resp.status_code}")
        except Exception as exc:
            print(f"[WEBHOOK ERROR] {exc}")

    threading.Thread(target=_send, daemon=True).start()


# ═══════════════════════════════════════════════════════════════════════════
#  GMAIL ALERT
# ═══════════════════════════════════════════════════════════════════════════

_last_email_time: float = 0.0
_warned_empty_email: bool = False


def send_unknown_alert():
    """
    Send a Gmail alert when an Unknown face is detected.
    Respects EMAIL_COOLDOWN between successive sends.
    Does nothing if ENABLE_EMAIL is False or credentials are empty.
    """
    global _last_email_time, _warned_empty_email
    if not ENABLE_EMAIL:
        return
    if not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECEIVER):
        if not _warned_empty_email:
            print("[WARNING] Gmail alerts are enabled, but email credentials are incomplete. Skipping email alert.")
            _warned_empty_email = True
        return

    now = time.time()
    if now - _last_email_time < EMAIL_COOLDOWN:
        return

    _last_email_time = now

    def _send():
        try:
            msg = EmailMessage()
            msg["Subject"] = "⚠️ Unknown Face Detected – Attendance System"
            msg["From"]    = EMAIL_SENDER
            msg["To"]      = EMAIL_RECEIVER
            msg.set_content(
                f"An unrecognised face was detected by the attendance system.\n\n"
                f"Date : {datetime.now().strftime('%Y-%m-%d')}\n"
                f"Time : {datetime.now().strftime('%H:%M:%S')}\n\n"
                f"Please review the camera feed."
            )
            with smtplib.SMTP(SMTP_HOST, SMTP_PORT) as server:
                server.starttls()
                server.login(EMAIL_SENDER, EMAIL_PASSWORD)
                server.send_message(msg)
            print("[EMAIL] Unknown-face alert sent.")
        except Exception as exc:
            print(f"[EMAIL ERROR] {exc}")

    threading.Thread(target=_send, daemon=True).start()


# ═══════════════════════════════════════════════════════════════════════════
#  HUD HELPERS
# ═══════════════════════════════════════════════════════════════════════════

def draw_hud(frame, face_count: int, mode: str):
    """Overlay date, time, face count and current mode on the frame."""
    now        = datetime.now()
    date_str   = now.strftime("%Y-%m-%d")
    time_str   = now.strftime("%H:%M:%S")

    h, w = frame.shape[:2]

    # Semi-transparent top banner
    overlay = frame.copy()
    cv2.rectangle(overlay, (0, 0), (w, 70), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.55, frame, 0.45, 0, frame)

    cv2.putText(frame, f"Date: {date_str}",
                (10, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (200, 230, 255), 1)
    cv2.putText(frame, f"Time: {time_str}",
                (10, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.60, (200, 230, 255), 1)
    cv2.putText(frame, f"Faces: {face_count}  Cutoff: {CUTOFF_TIME}",
                (w - 240, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (100, 255, 100), 1)
    cv2.putText(frame, f"Mode: {mode}",
                (w - 240, 46), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (100, 200, 255), 1)

    # Bottom hint bar
    cv2.putText(frame, "'q' quit   'e' toggle Entry/Exit mode",
                (10, h - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (160, 160, 160), 1)


def draw_face_box(frame, x, y, w, h, name: str, conf: float):
    """Draw a bounding box and label for one detected face.

    Both known and unknown faces show the raw LBPH confidence score so the
    threshold (CONF_THRESHOLD) can be tuned easily during demos.
    Format:  "Name (42)"  or  "Unknown (87)"
    Lower confidence = better match; threshold default is 50.
    """
    known   = name != "Unknown"
    colour  = (0, 200, 0) if known else (0, 0, 220)
    label   = f"{name}  ({conf:.0f})"   # always show score for calibration

    cv2.rectangle(frame, (x, y), (x + w, y + h), colour, 2)

    # Label background chip
    (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.6, 1)
    cv2.rectangle(frame, (x, y - th - 8), (x + tw + 6, y), colour, -1)
    cv2.putText(frame, label,
                (x + 3, y - 5),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)


# ═══════════════════════════════════════════════════════════════════════════
#  MAIN RECOGNITION LOOP
# ═══════════════════════════════════════════════════════════════════════════

def run_attendance():
    preflight_check()
    validate_alert_config()

    students  = load_students()
    recognizer = cv2.face.LBPHFaceRecognizer_create()
    recognizer.read(TRAINER_FILE)
    cascade    = cv2.CascadeClassifier(CASCADE_PATH)

    cam = cv2.VideoCapture(0)
    cam.set(cv2.CAP_PROP_FRAME_WIDTH,  FRAME_WIDTH)
    cam.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)

    if not cam.isOpened():
        print("[ERROR] Cannot open webcam.")
        sys.exit(1)

    print("\n[INFO] Attendance system running.")
    print(f"       Confidence threshold : {CONF_THRESHOLD}")
    print(f"       Late cutoff          : {CUTOFF_TIME}")
    print(f"       Webhook              : {'ON' if ENABLE_WEBHOOK else 'OFF'}")
    print(f"       Gmail alerts         : {'ON' if ENABLE_EMAIL  else 'OFF'}")
    print("       Keys → 'q' quit  |  'e' toggle Entry/Exit mode\n")

    session_logged: set  = set()   # names logged this session (dedup)
    event_mode:     str  = "Entry" # toggled by 'e'
    unknown_seen:   bool = False   # tracks Unknown in current frame

    while True:
        ret, frame = cam.read()
        if not ret:
            continue

        frame = cv2.resize(frame, (FRAME_WIDTH, FRAME_HEIGHT))
        gray  = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        gray  = cv2.equalizeHist(gray)   # improves recognition in poor light

        faces = cascade.detectMultiScale(
            gray,
            scaleFactor=1.2,
            minNeighbors=5,
            minSize=(60, 60)
        )

        face_count   = len(faces)
        unknown_seen = False

        for (x, y, w, h) in faces:
            face_roi = gray[y:y + h, x:x + w]
            label, conf = recognizer.predict(face_roi)
            name = label_to_name(students, label) if conf < CONF_THRESHOLD else "Unknown"

            draw_face_box(frame, x, y, w, h, name, conf)

            if name == "Unknown":
                unknown_seen = True
                send_unknown_alert()
            else:
                # Log attendance (duplicate-safe)
                newly_logged = log_attendance(name, session_logged)
                if newly_logged or True:   # still post webhook on every sighting
                    post_webhook(name, event_mode)

        draw_hud(frame, face_count, event_mode)

        cv2.imshow("Attendance System  —  'q' quit  'e' Entry/Exit", frame)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            print("[i] Quit requested.")
            break
        elif key == ord('e'):
            event_mode = "Exit" if event_mode == "Entry" else "Entry"
            print(f"[i] Mode switched to: {event_mode}")

    cam.release()
    cv2.destroyAllWindows()
    print(f"\n[DONE] Session ended. Students logged: {len(session_logged)}")
    if session_logged:
        print("       " + ", ".join(sorted(session_logged)))
    print(f"       Attendance saved → {ATTENDANCE_FILE}")


# ═══════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════

def main():
    print("=" * 60)
    print("  Smart Classroom Attendance System")
    print("=" * 60)
    run_attendance()


if __name__ == "__main__":
    main()
