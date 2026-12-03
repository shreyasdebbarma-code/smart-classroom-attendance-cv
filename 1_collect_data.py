"""
Module 1: Student Registration & Dataset Capture
=================================================
- Validates Student ID (numeric) and Student Name (alphabetic).
- Saves / updates ID-to-Name mapping in students.json
  (index 0 is kept empty so label indices align with LBPH internals).
- Auto-creates the datasets/ folder if it doesn't exist.
- Captures 200 cropped grayscale face images: User.<id>.<count>.jpg
- Press 's' at any time to snap and save a full-colour + grayscale
  reference photo pair before the 200-sample loop continues.
- Press 'q' to quit early.
"""

import cv2
import os
import json
import sys

# ── Constants ──────────────────────────────────────────────────────────────
CASCADE_PATH  = "haarcascade_frontalface_default.xml"
DATASET_DIR   = "datasets"
STUDENTS_FILE = "students.json"
SAMPLE_COUNT  = 200          # target face crops per student


# ── 1. Pre-flight check ────────────────────────────────────────────────────
def preflight_check():
    if not os.path.isfile(CASCADE_PATH):
        print(f"[ERROR] '{CASCADE_PATH}' not found in the project root.")
        print("        Please place the Haar Cascade XML file there and retry.")
        sys.exit(1)
    print(f"[OK] Haar Cascade found: {CASCADE_PATH}")


# ── 2. Input validation ────────────────────────────────────────────────────
def get_student_id() -> int:
    while True:
        raw = input("Enter Student ID (numeric): ").strip()
        if raw.isdigit() and int(raw) > 0:
            return int(raw)
        print("[!] Student ID must be a positive integer. Try again.")


def get_student_name() -> str:
    while True:
        raw = input("Enter Student Name (alphabetic, spaces allowed): ").strip()
        # Allow letters and single spaces between words
        cleaned = raw.replace(" ", "")
        if cleaned.isalpha() and len(cleaned) > 0:
            return raw.title()   # normalise to Title Case
        print("[!] Name must contain only letters (spaces allowed). Try again.")


# ── 3. students.json helpers ───────────────────────────────────────────────
def load_students() -> list:
    """Return the JSON list; index 0 is always kept as empty string."""
    if os.path.isfile(STUDENTS_FILE):
        with open(STUDENTS_FILE, "r") as f:
            data = json.load(f)
        # Ensure it's a list with index 0 reserved
        if not isinstance(data, list):
            data = [""]
        if len(data) == 0 or data[0] != "":
            data.insert(0, "")
        return data
    # First run → create skeleton
    return [""]


def save_students(data: list):
    with open(STUDENTS_FILE, "w") as f:
        json.dump(data, f, indent=2)


def register_student(student_id: int, name: str, data: list) -> list:
    """Extend / update the list so data[student_id] == name."""
    # Pad list if necessary
    while len(data) <= student_id:
        data.append("")
    if data[student_id] and data[student_id] != name:
        print(f"[!] ID {student_id} was previously mapped to '{data[student_id]}'.")
        overwrite = input("    Overwrite? (y/n): ").strip().lower()
        if overwrite != "y":
            print("[i] Keeping existing name. Proceeding with dataset capture.")
            return data
    data[student_id] = name
    save_students(data)
    print(f"[OK] Registered: ID={student_id}  Name='{name}'  → saved to {STUDENTS_FILE}")
    return data


# ── 4. Datasets folder ─────────────────────────────────────────────────────
def ensure_dataset_dir():
    os.makedirs(DATASET_DIR, exist_ok=True)
    print(f"[OK] Dataset directory ready: {DATASET_DIR}/")


# ── 5. Face capture ────────────────────────────────────────────────────────
def capture_faces(student_id: int, name: str):
    """Open webcam, detect faces, save 200 grayscale crops + optional snaps."""
    face_cascade = cv2.CascadeClassifier(CASCADE_PATH)
    cam = cv2.VideoCapture(0)

    if not cam.isOpened():
        print("[ERROR] Could not open webcam. Check if it is connected and not in use.")
        sys.exit(1)

    print("\n[INFO] Webcam started.")
    print(f"       Collecting {SAMPLE_COUNT} face samples for ID={student_id} ({name}).")
    print("       Keys → 's' : save colour+grey reference snap  |  'q' : quit early\n")

    count = 0   # number of face crops saved so far

    while count < SAMPLE_COUNT:
        ret, frame = cam.read()
        if not ret:
            print("[WARNING] Failed to grab frame. Retrying…")
            continue

        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        faces = face_cascade.detectMultiScale(
            gray,
            scaleFactor=1.3,
            minNeighbors=5,
            minSize=(60, 60)
        )

        for (x, y, w, h) in faces:
            count += 1
            face_gray = gray[y:y + h, x:x + w]

            filename = os.path.join(DATASET_DIR, f"User.{student_id}.{count}.jpg")
            cv2.imwrite(filename, face_gray)

            # Annotate live feed
            cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 200, 0), 2)
            cv2.putText(
                frame,
                f"Sample {count}/{SAMPLE_COUNT}",
                (x, y - 10),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 200, 0), 2
            )

            if count >= SAMPLE_COUNT:
                break   # stop processing more faces in this frame

        # HUD overlay
        cv2.putText(
            frame,
            f"ID: {student_id}  Name: {name}",
            (10, 25),
            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 0), 2
        )
        cv2.putText(
            frame,
            f"Captured: {count}/{SAMPLE_COUNT}  |  's'=snap  'q'=quit",
            (10, 55),
            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1
        )
        cv2.imshow("Face Data Collection  —  Press 'q' to quit", frame)

        key = cv2.waitKey(1) & 0xFF

        if key == ord('s'):
            # Save a full-colour and a grayscale reference snapshot
            snap_colour = os.path.join(DATASET_DIR, f"Ref.{student_id}.colour.jpg")
            snap_grey   = os.path.join(DATASET_DIR, f"Ref.{student_id}.grey.jpg")
            cv2.imwrite(snap_colour, frame)
            cv2.imwrite(snap_grey,   gray)
            print(f"[SNAP] Reference photos saved:\n"
                  f"       Colour → {snap_colour}\n"
                  f"       Grey   → {snap_grey}")

        elif key == ord('q'):
            print(f"[i] Quit requested. Saved {count} samples so far.")
            break

    cam.release()
    cv2.destroyAllWindows()

    print(f"\n[DONE] Dataset capture complete. Total samples saved: {count}")
    if count < SAMPLE_COUNT:
        print(f"[i] Only {count}/{SAMPLE_COUNT} samples collected. "
              "Re-run to top up if needed.")


# ── Entry point ────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("  Student Registration & Face Dataset Collection")
    print("=" * 60)

    preflight_check()

    student_id   = get_student_id()
    student_name = get_student_name()

    students = load_students()
    students = register_student(student_id, student_name, students)

    ensure_dataset_dir()
    capture_faces(student_id, student_name)


if __name__ == "__main__":
    main()
