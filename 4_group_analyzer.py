"""
Module 4: Offline Group Photo Face Counter & Visualizer
========================================================
• Accepts a path to a group photo (JPG / PNG / BMP).
• Runs Haar Cascade face detection to count all visible faces.
• Draws numbered bounding boxes on a copy of the image.
• Prints a summary table (face index + bounding-box coords).
• Saves the annotated image as  <original_name>_annotated.jpg
  in the same folder as the source image.
• Interactive: after displaying the result, press any key or
  close the window to continue.

Usage:
    python 4_group_analyzer.py                    # prompts for image path
    python 4_group_analyzer.py path/to/photo.jpg  # via command-line arg
"""

import cv2
import os
import sys

# ═══════════════════════════════════════════════════════════════════════════
#  CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════════

CASCADE_PATH = "haarcascade_frontalface_default.xml"

# Detection parameters — tweak for different photo styles
SCALE_FACTOR  = 1.1   # pyramid down-scale factor per step
MIN_NEIGHBORS = 4     # higher → fewer but more reliable detections
MIN_FACE_SIZE = (30, 30)   # smallest face region to detect (pixels)

# Display: cap the preview window so it fits typical screens
MAX_DISPLAY_WIDTH  = 1280
MAX_DISPLAY_HEIGHT = 720

# Annotation colours (BGR)
BOX_COLOUR    = (0, 215, 255)   # gold
NUMBER_COLOUR = (255, 255, 255) # white
TAG_BG_COLOUR = (0, 140, 180)   # teal chip background


# ═══════════════════════════════════════════════════════════════════════════
#  PRE-FLIGHT
# ═══════════════════════════════════════════════════════════════════════════

def preflight_check():
    if not os.path.isfile(CASCADE_PATH):
        print(f"[ERROR] Haar Cascade not found: {CASCADE_PATH}")
        print("        Place haarcascade_frontalface_default.xml in the project root.")
        sys.exit(1)


# ═══════════════════════════════════════════════════════════════════════════
#  IMAGE INPUT
# ═══════════════════════════════════════════════════════════════════════════

def get_image_path() -> str:
    """Return path from CLI arg or interactive prompt; validates existence."""
    if len(sys.argv) > 1:
        path = sys.argv[1].strip()
    else:
        path = input("Enter path to group photo (JPG/PNG/BMP): ").strip().strip('"')

    if not os.path.isfile(path):
        print(f"[ERROR] File not found: {path}")
        sys.exit(1)

    ext = os.path.splitext(path)[1].lower()
    if ext not in {".jpg", ".jpeg", ".png", ".bmp", ".tiff", ".tif"}:
        print(f"[ERROR] Unsupported file type: {ext}")
        print("        Supported: jpg, jpeg, png, bmp, tiff")
        sys.exit(1)

    return path


# ═══════════════════════════════════════════════════════════════════════════
#  DETECTION
# ═══════════════════════════════════════════════════════════════════════════

def detect_faces(image_path: str) -> tuple:
    """
    Load image, run Haar Cascade detection.
    Returns (original_bgr, grey, list_of_(x,y,w,h)).
    """
    img = cv2.imread(image_path)
    if img is None:
        print(f"[ERROR] OpenCV could not read the image: {image_path}")
        sys.exit(1)

    gray    = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    gray_eq = cv2.equalizeHist(gray)   # normalise contrast

    cascade = cv2.CascadeClassifier(CASCADE_PATH)
    faces   = cascade.detectMultiScale(
        gray_eq,
        scaleFactor=SCALE_FACTOR,
        minNeighbors=MIN_NEIGHBORS,
        minSize=MIN_FACE_SIZE,
        flags=cv2.CASCADE_SCALE_IMAGE
    )

    # detectMultiScale returns a numpy array or empty tuple
    if len(faces) == 0:
        return img, gray, []

    # Sort faces left-to-right, top-to-bottom for consistent numbering
    faces_list = sorted(faces.tolist(), key=lambda f: (f[1] // 80, f[0]))
    return img, gray, faces_list


# ═══════════════════════════════════════════════════════════════════════════
#  ANNOTATION
# ═══════════════════════════════════════════════════════════════════════════

def annotate_image(img, faces: list):
    """
    Draw bounding boxes and sequential face numbers on a copy of `img`.
    Returns the annotated image.
    """
    annotated = img.copy()

    for idx, (x, y, w, h) in enumerate(faces, start=1):
        # Bounding box
        cv2.rectangle(annotated, (x, y), (x + w, y + h), BOX_COLOUR, 2)

        # Number chip (top-left corner of box)
        label  = str(idx)
        font   = cv2.FONT_HERSHEY_DUPLEX
        fscale = max(0.5, min(1.0, w / 120))   # scale chip to face size
        thick  = 1

        (tw, th), baseline = cv2.getTextSize(label, font, fscale, thick)
        chip_x2 = x + tw + 10
        chip_y2 = y

        # Keep chip inside image bounds
        chip_y1 = max(0, y - th - baseline - 6)

        cv2.rectangle(annotated, (x, chip_y1), (chip_x2, chip_y2),
                      TAG_BG_COLOUR, -1)
        cv2.putText(annotated, label,
                    (x + 5, chip_y2 - baseline - 2),
                    font, fscale, NUMBER_COLOUR, thick, cv2.LINE_AA)

    # Summary banner at the bottom
    h_img, w_img = annotated.shape[:2]
    banner_text  = f"Total Faces Detected: {len(faces)}"
    font_banner  = cv2.FONT_HERSHEY_SIMPLEX
    (bw, bh), _  = cv2.getTextSize(banner_text, font_banner, 0.8, 2)

    overlay = annotated.copy()
    cv2.rectangle(overlay, (0, h_img - bh - 20), (w_img, h_img), (20, 20, 20), -1)
    cv2.addWeighted(overlay, 0.65, annotated, 0.35, 0, annotated)

    cv2.putText(annotated, banner_text,
                ((w_img - bw) // 2, h_img - 8),
                font_banner, 0.8, (0, 230, 115), 2, cv2.LINE_AA)

    return annotated


# ═══════════════════════════════════════════════════════════════════════════
#  SAVE OUTPUT
# ═══════════════════════════════════════════════════════════════════════════

def save_annotated(image_path: str, annotated) -> str:
    """Save annotated image; returns the output path."""
    base, _ = os.path.splitext(image_path)
    out_path = base + "_annotated.jpg"
    cv2.imwrite(out_path, annotated, [cv2.IMWRITE_JPEG_QUALITY, 95])
    return out_path


# ═══════════════════════════════════════════════════════════════════════════
#  DISPLAY (fit to screen)
# ═══════════════════════════════════════════════════════════════════════════

def display_result(annotated, title: str):
    """Show the annotated image scaled to fit MAX_DISPLAY dimensions."""
    h, w = annotated.shape[:2]
    scale = min(MAX_DISPLAY_WIDTH / w, MAX_DISPLAY_HEIGHT / h, 1.0)
    if scale < 1.0:
        display = cv2.resize(annotated,
                             (int(w * scale), int(h * scale)),
                             interpolation=cv2.INTER_AREA)
    else:
        display = annotated

    cv2.imshow(title, display)
    print("\n[INFO] Displaying annotated image. Press any key or close to exit.")
    cv2.waitKey(0)
    cv2.destroyAllWindows()


# ═══════════════════════════════════════════════════════════════════════════
#  SUMMARY TABLE
# ═══════════════════════════════════════════════════════════════════════════

def print_summary(image_path: str, faces: list, out_path: str):
    print("\n" + "=" * 56)
    print(f"  Group Photo Analysis — {os.path.basename(image_path)}")
    print("=" * 56)
    print(f"  Total faces detected : {len(faces)}")
    print("-" * 56)
    if faces:
        print(f"  {'#':>3}  {'X':>5}  {'Y':>5}  {'Width':>7}  {'Height':>7}")
        print(f"  {'-'*3}  {'-'*5}  {'-'*5}  {'-'*7}  {'-'*7}")
        for idx, (x, y, w, h) in enumerate(faces, start=1):
            print(f"  {idx:>3}  {x:>5}  {y:>5}  {w:>7}  {h:>7}")
    print("-" * 56)
    print(f"  Annotated image saved → {out_path}")
    print("=" * 56 + "\n")


# ═══════════════════════════════════════════════════════════════════════════
#  ENTRY POINT
# ═══════════════════════════════════════════════════════════════════════════

def main():
    print("=" * 56)
    print("  Group Photo Face Counter & Visualizer")
    print("=" * 56)

    preflight_check()

    image_path = get_image_path()
    print(f"\n[INFO] Loading image: {image_path}")

    img, gray, faces = detect_faces(image_path)
    h_px, w_px       = img.shape[:2]
    print(f"[INFO] Image size    : {w_px} × {h_px} px")
    print(f"[INFO] Faces found   : {len(faces)}")

    if len(faces) == 0:
        print("[!] No faces detected.")
        print("    Try a clearer photo, or adjust SCALE_FACTOR / MIN_NEIGHBORS.")
        sys.exit(0)

    annotated = annotate_image(img, faces)
    out_path  = save_annotated(image_path, annotated)

    print_summary(image_path, faces, out_path)
    display_result(annotated, f"Group Analyzer — {len(faces)} faces")


if __name__ == "__main__":
    main()
