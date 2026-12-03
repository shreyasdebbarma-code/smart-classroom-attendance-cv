"""
Module 2: LBPH Face Recognizer Training
========================================
- Scans all User.<id>.<count>.jpg images inside datasets/.
- Builds label and image arrays aligned with the students.json mapping
  (index 0 is kept empty, so label N maps to students[N]).
- Trains cv2.face.LBPHFaceRecognizer_create() on collected samples.
- Saves the trained model as Trainer.yml in the project root.
"""

import cv2
import os
import json
import numpy as np
import sys

# ── Constants ──────────────────────────────────────────────────────────────
CASCADE_PATH  = "haarcascade_frontalface_default.xml"
DATASET_DIR   = "datasets"
STUDENTS_FILE = "students.json"
TRAINER_FILE  = "Trainer.yml"


# ── 1. Pre-flight check ────────────────────────────────────────────────────
def preflight_check():
    if not os.path.isfile(CASCADE_PATH):
        print(f"[ERROR] '{CASCADE_PATH}' not found in the project root.")
        sys.exit(1)
    print(f"[OK] Haar Cascade found: {CASCADE_PATH}")

    if not os.path.isdir(DATASET_DIR):
        print(f"[ERROR] Dataset directory '{DATASET_DIR}/' does not exist.")
        print("        Run 1_collect_data.py first to gather face samples.")
        sys.exit(1)

    if not os.path.isfile(STUDENTS_FILE):
        print(f"[ERROR] '{STUDENTS_FILE}' not found.")
        print("        Run 1_collect_data.py first to register at least one student.")
        sys.exit(1)

    print(f"[OK] Dataset directory found: {DATASET_DIR}/")
    print(f"[OK] Students file found:     {STUDENTS_FILE}")


# ── 2. Load students mapping ───────────────────────────────────────────────
def load_students() -> list:
    with open(STUDENTS_FILE, "r") as f:
        data = json.load(f)
    if not isinstance(data, list) or len(data) < 2:
        print("[ERROR] students.json is empty or malformed. "
              "Run 1_collect_data.py first.")
        sys.exit(1)
    # Summarise known mappings (skip index 0 which is always "")
    print("\n[INFO] Registered students:")
    for idx, name in enumerate(data):
        if idx == 0:
            continue
        if name:
            print(f"       [{idx}] {name}")
    print()
    return data


# ── 3. Build training data ─────────────────────────────────────────────────
def get_images_and_labels() -> tuple:
    """
    Walk datasets/ and collect (image_array, label_int) pairs.

    Filename convention:  User.<id>.<count>.jpg
    Reference snaps       Ref.<id>.colour.jpg / Ref.<id>.grey.jpg are skipped.
    """
    face_samples = []
    ids          = []
    skipped      = 0

    image_files = sorted(os.listdir(DATASET_DIR))

    for fname in image_files:
        if not fname.lower().endswith(".jpg"):
            continue

        # Only process files matching the User.<id>.<count>.jpg pattern
        if not fname.startswith("User."):
            skipped += 1
            continue

        parts = fname.split(".")
        # Expected: ["User", "<id>", "<count>", "jpg"]
        if len(parts) != 4:
            print(f"[WARNING] Unexpected filename format, skipping: {fname}")
            skipped += 1
            continue

        try:
            label = int(parts[1])
        except ValueError:
            print(f"[WARNING] Cannot parse ID from filename, skipping: {fname}")
            skipped += 1
            continue

        img_path = os.path.join(DATASET_DIR, fname)
        img      = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)

        if img is None:
            print(f"[WARNING] Could not read image, skipping: {fname}")
            skipped += 1
            continue

        face_samples.append(img)
        ids.append(label)

    print(f"[INFO] Images loaded   : {len(face_samples)}")
    if skipped:
        print(f"[INFO] Files skipped   : {skipped}  "
              "(reference snaps, bad names, unreadable files)")

    if len(face_samples) == 0:
        print("[ERROR] No valid training images found in datasets/.")
        print("        Run 1_collect_data.py first to collect face samples.")
        sys.exit(1)

    unique_labels = sorted(set(ids))
    print(f"[INFO] Unique student IDs in dataset: {unique_labels}\n")

    return face_samples, np.array(ids, dtype=np.int32)


# ── 4. Train and save ──────────────────────────────────────────────────────
def train_and_save(face_samples: list, ids: np.ndarray):
    print("[INFO] Initialising LBPH Face Recognizer…")
    recognizer = cv2.face.LBPHFaceRecognizer_create()

    print("[INFO] Training… (this may take a moment)")
    recognizer.train(face_samples, ids)

    recognizer.write(TRAINER_FILE)
    print(f"[OK]  Model saved → {TRAINER_FILE}")

    # Quick sanity check: re-load and inspect
    check = cv2.face.LBPHFaceRecognizer_create()
    check.read(TRAINER_FILE)
    print(f"[OK]  Model verified (re-loaded from disk).")
    print(f"      LBPH radius={check.getRadius()}, "
          f"neighbors={check.getNeighbors()}, "
          f"grid_x={check.getGridX()}, "
          f"grid_y={check.getGridY()}")


# ── Entry point ────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("  LBPH Face Recognizer — Model Training")
    print("=" * 60)

    preflight_check()
    load_students()   # display registered students (informational)

    face_samples, ids = get_images_and_labels()
    train_and_save(face_samples, ids)

    print("\n[DONE] Training complete.")
    print(f"       Next step → run 3_attendance_system.py")


if __name__ == "__main__":
    main()
