# Project Specification: Smart Classroom Attendance & Security System

## 1. Environment & Technical Constraints
- **Workspace Path:** `C:\Users\shrey\Desktop\college\training\project`
- **Python Version:** Python 3.13.5 (running inside local `venv`)
- **Pre-existing Assets:** `haarcascade_frontalface_default.xml` is already located in the project root directory.
- **Allowed Libraries Only:** `cv2` (`opencv-contrib-python`), `numpy`, `PIL` (`pillow`), `openpyxl`, `requests`, `smtplib`, `email.message`, `tkinter`, `datetime`, `os`, `time`.
- **Out of Scope:** Do NOT use Flask, Django, SQL databases, YOLO, MediaPipe, or Git/GitHub workflows. All storage must use local files (`.jpg`, `.yml`, `.xlsx`) and an optional Google Apps Script Webhook URL.

---

## 2. Directory & File Architecture
```text
project/
├── haarcascade_frontalface_default.xml   # Existing Haar Cascade model
├── datasets/                             # Auto-created folder for cropped face samples
├── students.json                         # Local ID-to-Name mapping store
├── Trainer.yml                           # Generated LBPH trained model
├── attendance.xlsx                       # Auto-generated Excel attendance log
├── 1_collect_data.py                     # Module 1: Student Registration & Dataset Capture
├── 2_train_model.py                      # Module 2: LBPH Face Recognizer Training
├── 3_attendance_system.py                # Module 3: Live Recognition, Logging & Alerts
├── 4_group_analyzer.py                   # Module 4: Offline Group Photo Face Counter
└── main_app.py                           # Module 5: Tkinter Desktop Control Panel