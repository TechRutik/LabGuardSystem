import cv2
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

CAMERA_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = CAMERA_DIR.parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

load_dotenv(PROJECT_ROOT / ".env")

from cameras.cam02.audio_alert import AlertWorker
from cameras.cam02.detection.object_detector import (
    ObjectDetector,
    SNACK_DETECTION_INTERVAL
)
from database.mongodb import (
    save_live_people_count,
    save_object_event
)
from cameras.config_watcher import (
    CameraConfigWatcher,
    wait_for_camera_config
)

# ============================================================
# CONFIGURATION
# ============================================================

CAMERA_ID = "CAM02"
WINDOW_NAME = "LabGuard CAM02"

ROI_FILE = CAMERA_DIR / "data" / "rois.json"
OBJECT_SNAPSHOT_DIR = PROJECT_ROOT / "snapshots" / "objects"

DETECTION_INTERVAL = 4
DETECTION_WIDTH = 640
ALERT_REPEAT_SECONDS = 60
OBJECT_PRESENCE_GRACE_SECONDS = 5
OBJECT_DETECTION_STALE_SECONDS = 3
PEOPLE_COUNT_PUBLISH_INTERVAL_SECONDS = 10
TELEGRAM_BOT_TOKEN = os.getenv("LABGUARD_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("LABGUARD_CHAT_ID", "").strip()

# COCO classes supported by yolo11n.pt.
PROHIBITED_OBJECTS = {
    "bottle",
    "banana",
    "apple",
    "orange",
    "sandwich",
    "pizza",
    "cake",
    "hot dog",
    "cup",
    "donut",
    "broccoli",
    "carrot",
    "backpack",
    "handbag",
    "suitcase"
}

ALERT_COOLDOWN_SECONDS = ALERT_REPEAT_SECONDS
GENERAL_MIN_CONFIDENCE = {
    "food": 0.60,
    "bottle": 0.60,
    "bag": 0.65
}
CUSTOM_MIN_CONFIDENCE = 0.62
CUSTOM_FOOD_LABELS = {
    "biscuit",
    "box ice cream",
    "cake",
    "chips",
    "chocolate",
    "chocolate wafer",
    "corn flakes",
    "cracker",
    "gum",
    "ice cream",
    "oatmeal",
    "wafer"
}
ALERT_MESSAGES = {
    "food": "Food is not allowed in the lab. Please follow the lab rules.",
    "bottle": "Bottles are not allowed in the lab. Please follow the lab rules.",
    "bag": "Bags are not allowed in the lab. Please follow the lab rules."
}


class CameraStream:

    def __init__(self, url):
        self.url = url
        self.cap = None
        self.url_change_requested = threading.Event()

    def update_url(self, url):
        if url and url != self.url:
            self.url = url
            self.url_change_requested.set()

    def connect(self):
        print("Connecting to CAM02...")
        print(f"URL: {self.url}")

        if self.cap is not None:
            self.release()

        self.cap = cv2.VideoCapture(self.url)

        if not self.cap.isOpened():
            print("ERROR: Cannot open CAM02.")
            self.release()
            return False

        # Keep RTSP/webcam frames fresh when downstream processing is busy.
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        print("CAM02 connected successfully.")
        return True

    def connect_until_available(self):
        while True:
            self.url_change_requested.clear()
            if self.connect():
                return
            print("CAM02 unavailable; retrying in 5 seconds.")
            time.sleep(5)

    def read(self):
        if self.url_change_requested.is_set():
            self.url_change_requested.clear()
            self.release()
            self.connect_until_available()

        if self.cap is None:
            return False, None

        return self.cap.read()

    def release(self):
        if self.cap is not None:
            self.cap.release()
            self.cap = None


# ============================================================
# RESTRICTED AREA
# ============================================================

def load_restricted_area():

    if not os.path.exists(ROI_FILE):
        return None

    try:

        with open(ROI_FILE, "r") as file:
            data = json.load(file)

        return data.get("restricted_area")

    except Exception as e:

        print("Could not load restricted area:", e)
        return None


def point_inside_roi(x, y, roi):

    if roi is None:
        return False

    rx = roi["x"]
    ry = roi["y"]
    rw = roi["width"]
    rh = roi["height"]

    return (
        rx <= x <= rx + rw
        and
        ry <= y <= ry + rh
    )


def scale_roi(roi, source_shape, target_shape):

    if roi is None:
        return None

    scale_x = target_shape[1] / source_shape[1]
    scale_y = target_shape[0] / source_shape[0]

    return {
        "x": int(roi["x"] * scale_x),
        "y": int(roi["y"] * scale_y),
        "width": int(roi["width"] * scale_x),
        "height": int(roi["height"] * scale_y)
    }


def get_restricted_category(class_name, is_custom=False):

    name = class_name.casefold()

    if "bottle" in name:
        return "bottle"

    if name in {"bag", "backpack", "handbag", "suitcase"} or "bag" in name:
        return "bag"

    if is_custom:
        return "food" if name in CUSTOM_FOOD_LABELS else None

    if name in PROHIBITED_OBJECTS:
        return "food"

    return None


def update_detection_confirmations(confirmations, detections, is_custom=False):
    """Require a restricted class to appear in two model results in a row."""
    current = set()
    minimum_confidence = CUSTOM_MIN_CONFIDENCE if is_custom else None

    for detection in detections:
        category = get_restricted_category(
            detection["class_name"],
            is_custom=is_custom
        )
        if not category:
            continue

        threshold = minimum_confidence or GENERAL_MIN_CONFIDENCE[category]
        if float(detection["confidence"]) < threshold:
            continue

        current.add((category, detection["class_name"].casefold()))

    for key in list(confirmations):
        if key not in current:
            confirmations.pop(key, None)
    for key in current:
        confirmations[key] = min(confirmations.get(key, 0) + 1, 2)


def is_confirmed_detection(detection, category, confirmations, is_custom=False):
    threshold = (
        CUSTOM_MIN_CONFIDENCE
        if is_custom
        else GENERAL_MIN_CONFIDENCE[category]
    )
    key = (category, detection["class_name"].casefold())
    return (
        float(detection["confidence"]) >= threshold
        and confirmations.get(key, 0) >= 2
    )


def is_alert_allowed(category, now, last_alert_times):

    last_alert_time = last_alert_times.get(category)
    if (
        last_alert_time is not None
        and now - last_alert_time < ALERT_COOLDOWN_SECONDS
    ):
        return False

    last_alert_times[category] = now
    return True


def capture_alert_image(frame, detections, detection_shape):

    evidence = frame.copy()
    scale_x = frame.shape[1] / detection_shape[1]
    scale_y = frame.shape[0] / detection_shape[0]
    colors = {
        "food": (0, 165, 255),
        "bottle": (0, 0, 255),
        "bag": (255, 0, 255)
    }

    for category, detection in detections:

        x1 = int(detection["x1"] * scale_x)
        y1 = int(detection["y1"] * scale_y)
        x2 = int(detection["x2"] * scale_x)
        y2 = int(detection["y2"] * scale_y)
        color = colors[category]
        label = "ALERT"

        cv2.rectangle(evidence, (x1, y1), (x2, y2), color, 3)
        cv2.putText(
            evidence,
            label,
            (x1, max(y1 - 10, 20)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            color,
            2
        )

    return evidence


def save_object_snapshot(image):

    timestamp = datetime.now()
    filename = f"restricted_object_{timestamp.strftime('%Y%m%d_%H%M%S_%f')}.jpg"
    path = OBJECT_SNAPSHOT_DIR / filename

    try:
        OBJECT_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        if not cv2.imwrite(str(path), image):
            print(f"Could not save restricted-object snapshot: {path}")
            return None
    except Exception as error:
        print("Could not save restricted-object snapshot:", error)
        return None

    return path.relative_to(PROJECT_ROOT).as_posix()


def send_telegram_object_alert(snapshot_path, detections):

    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        print("Telegram token or chat ID not configured; object alert not sent.")
        return False

    categories = sorted({category for category, _ in detections})
    category_alerts = "\n".join(
        ALERT_MESSAGES[category] for category in categories
    )
    caption = (
        f"LABGUARD ALERT\n{category_alerts}\n"
        f"Camera: {CAMERA_ID}\n"
        f"Time: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"
    )
    telegram_url = (
        f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    )
    image_path = PROJECT_ROOT / snapshot_path

    try:
        with image_path.open("rb") as photo:
            response = requests.post(
                telegram_url,
                data={"chat_id": TELEGRAM_CHAT_ID, "caption": caption},
                files={"photo": photo},
                timeout=15
            )

        if response.ok:
            print("Restricted-object Telegram alert sent successfully.")
            return True

        print("Restricted-object Telegram error:", response.text)
    except Exception as error:
        print("Restricted-object Telegram exception:", error)

    return False


def deliver_object_alert(frame, detection_shape, detections):
    """Save and send alert evidence outside the live camera loop."""
    evidence = capture_alert_image(
        frame,
        detections,
        detection_shape
    )
    snapshot_path = save_object_snapshot(evidence)
    if snapshot_path is None:
        return

    event_detections = [
        {
            "category": category,
            "class_name": detection["class_name"],
            "confidence": float(detection["confidence"]),
            "bbox": [
                int(detection["x1"]),
                int(detection["y1"]),
                int(detection["x2"]),
                int(detection["y2"])
            ]
        }
        for category, detection in detections
    ]

    try:
        save_object_event(
            camera_id=CAMERA_ID,
            detections=event_detections,
            snapshot_path=snapshot_path
        )
    except Exception as error:
        print("Could not save object event to MongoDB:", error)

    send_telegram_object_alert(snapshot_path, detections)


def get_camera_stream_url():
    _camera, stream_url = wait_for_camera_config(CAMERA_ID)
    return stream_url


def handle_restricted_object_alert(
    frame,
    detection_shape,
    detections,
    last_alert_times,
    alert_worker
):

    detections_by_category = {}
    for category, detection in detections:
        detections_by_category.setdefault(category, []).append(detection)

    now = time.monotonic()
    allowed_categories = [
        category
        for category in detections_by_category
        if is_alert_allowed(category, now, last_alert_times)
    ]

    if not allowed_categories:
        return

    alert_detections = [
        (category, detection)
        for category in allowed_categories
        for detection in detections_by_category[category]
    ]
    timestamp = datetime.now()
    messages = [ALERT_MESSAGES[category] for category in allowed_categories]
    print(
        f"{timestamp.strftime('%Y-%m-%d %H:%M:%S')} "
        f"Alert triggered: {', '.join(sorted(allowed_categories))}"
    )
    alert_worker.submit_messages(messages)


def run_detection(detector, frame, run_general, run_custom):

    general_detections = (
        detector.detect_objects(frame) if run_general else None
    )
    custom_detections = (
        detector.detect_custom_objects(frame) if run_custom else None
    )

    return general_detections, custom_detections


def select_restricted_area(frame):

    print("\n========================================")
    print("RESTRICTED AREA SELECTION")
    print("========================================")
    print("Drag the mouse to select the restricted area.")
    print("Press ENTER or SPACE to confirm.")
    print("Press C to cancel.")
    print("========================================")

    roi = cv2.selectROI(
        "SELECT RESTRICTED AREA",
        frame,
        fromCenter=False,
        showCrosshair=True
    )

    cv2.destroyWindow("SELECT RESTRICTED AREA")

    x, y, width, height = roi

    if width <= 0 or height <= 0:
        print("No area selected.")
        return None

    area = {
        "x": int(x),
        "y": int(y),
        "width": int(width),
        "height": int(height)
    }

    print("Selected area:")
    print(area)

    return area


def save_restricted_area(area):

    os.makedirs("data", exist_ok=True)

    data = {
        "restricted_area": area
    }

    with open(ROI_FILE, "w") as file:
        json.dump(data, file, indent=4)

    print(f"Restricted area saved to: {ROI_FILE}")


# ============================================================
# MAIN
# ============================================================

def main():

    # --------------------------------------------------------
    # CAMERA
    # --------------------------------------------------------

    try:
        camera_url = get_camera_stream_url()
    except Exception as error:
        print("Could not load CAM02 configuration from MongoDB:", error)
        return

    camera = CameraStream(camera_url)
    camera_config_watcher = CameraConfigWatcher(
        CAMERA_ID,
        camera_url,
        camera.update_url
    )
    camera_config_watcher.start()

    # Load the models while the camera stream is connecting so monitoring
    # can begin immediately after the first frames arrive.
    detector = ObjectDetector(
        model_path="models/yolo11n.pt",
        custom_model_path="models/snack_model.pt",
        confidence=0.45
    )

    camera.connect_until_available()

    ret, frame = camera.read()

    while not ret or frame is None:
        print("ERROR: Could not receive initial camera frame.")
        camera.release()
        print("CAM02 unavailable; retrying in 5 seconds.")
        time.sleep(5)
        camera.connect_until_available()
        ret, frame = camera.read()

    cv2.imshow(WINDOW_NAME, frame)
    cv2.waitKey(1)

    alert_worker = AlertWorker()
    detection_executor = ThreadPoolExecutor(max_workers=1)
    background_executor = ThreadPoolExecutor(max_workers=2)
    detection_future = None
    people_save_future = None
    alert_delivery_future = None

    # --------------------------------------------------------
    # LOAD OBJECT RESTRICTED AREA
    # --------------------------------------------------------

    restricted_area = load_restricted_area()

    # --------------------------------------------------------
    # STATUS
    # --------------------------------------------------------

    print("\n========================================")
    print("          CAM02 LAB MONITOR")
    print("========================================")

    print(
        f"Person counting      : ENABLED"
    )

    print(
        f"Restricted objects   : ENABLED"
    )

    print(
        f"Restricted area      : "
        f"{'SET' if restricted_area else 'NOT SET'}"
    )

    print("----------------------------------------")
    print("S = Toggle snack detection (ON)")
    print("R = Select restricted area")
    print("Q = Quit")
    print("========================================\n")

    # --------------------------------------------------------
    # DETECTION VARIABLES
    # --------------------------------------------------------

    frame_number = 0

    person_detections = []
    prohibited_detections = []
    snack_detections = []
    snack_detection_enabled = True
    last_snack_detection_time = None
    last_alert_times = {}
    general_confirmations = {}
    custom_confirmations = {}
    last_object_telegram_time = None
    last_restricted_object_seen_time = None

    person_count = 0
    last_person_count_error_log = 0.0
    last_person_count_published = None
    last_people_publish_time = 0.0
    last_detection_error_log = 0.0

    # --------------------------------------------------------
    # FPS
    # --------------------------------------------------------

    previous_time = time.time()
    fps_frames = 0
    fps = 0

    # ========================================================
    # LOOP
    # ========================================================

    while True:

        if people_save_future is not None and people_save_future.done():
            try:
                people_save_future.result()
            except Exception as error:
                now_monotonic = time.monotonic()
                if now_monotonic - last_person_count_error_log >= 30:
                    print("Could not publish CAM02 person count:", error)
                    last_person_count_error_log = now_monotonic
            people_save_future = None

        if alert_delivery_future is not None and alert_delivery_future.done():
            try:
                alert_delivery_future.result()
            except Exception as error:
                print("Could not complete restricted-object alert delivery:", error)
            alert_delivery_future = None

        ret, frame = camera.read()

        if not ret or frame is None:

            print(
                "ERROR: Failed to receive CAM02 frame; reconnecting."
            )

            camera.release()
            person_detections = []
            prohibited_detections = []
            snack_detections = []
            person_count = 0
            last_snack_detection_time = None
            last_restricted_object_seen_time = None
            general_confirmations.clear()
            custom_confirmations.clear()
            if detection_future is not None:
                detection_future.cancel()
                detection_future = None

            print("CAM02 unavailable; retrying in 5 seconds.")
            time.sleep(5)
            camera.connect_until_available()
            continue

        frame_number += 1
        fps_frames += 1

        # ----------------------------------------------------
        # RESIZE
        # ----------------------------------------------------

        original_width = frame.shape[1]

        scale = DETECTION_WIDTH / original_width

        small_frame = cv2.resize(
            frame,
            (
                DETECTION_WIDTH,
                int(frame.shape[0] * scale)
            )
        )
        detection_roi = scale_roi(
            restricted_area,
            frame.shape,
            small_frame.shape
        )

        # ----------------------------------------------------
        # YOLO DETECTION
        # ----------------------------------------------------

        if detection_future is not None and detection_future.done():
            try:
                general_results, custom_results = detection_future.result()
            except Exception as error:
                now_monotonic = time.monotonic()
                if now_monotonic - last_detection_error_log >= 30:
                    print("CAM02 object inference failed:", error)
                    last_detection_error_log = now_monotonic
                general_results, custom_results = None, None
                prohibited_detections = []
                snack_detections = []
                general_confirmations.clear()
                custom_confirmations.clear()
            detection_future = None

            if general_results is not None:
                person_detections = []
                prohibited_detections = []

                for detection in general_results:
                    name = detection["class_name"]

                    if name == "person":
                        person_detections.append(detection)
                        continue

                    if name in PROHIBITED_OBJECTS:
                        center_x = (detection["x1"] + detection["x2"]) // 2
                        center_y = (detection["y1"] + detection["y2"]) // 2

                        if point_inside_roi(center_x, center_y, detection_roi):
                            prohibited_detections.append(detection)

                update_detection_confirmations(
                    general_confirmations,
                    prohibited_detections
                )

                person_count = len(person_detections)
                now_monotonic = time.monotonic()
                if (
                    people_save_future is None
                    and (
                        person_count != last_person_count_published
                        or now_monotonic - last_people_publish_time
                        >= PEOPLE_COUNT_PUBLISH_INTERVAL_SECONDS
                    )
                ):
                    people_save_future = background_executor.submit(
                        save_live_people_count,
                        CAMERA_ID,
                        person_count
                    )
                    last_person_count_published = person_count
                    last_people_publish_time = now_monotonic

            if custom_results is not None and snack_detection_enabled:
                snack_detections = []

                for detection in custom_results:
                    center_x = (detection["x1"] + detection["x2"]) // 2
                    center_y = (detection["y1"] + detection["y2"]) // 2

                    if point_inside_roi(center_x, center_y, detection_roi):
                        snack_detections.append(detection)

                update_detection_confirmations(
                    custom_confirmations,
                    snack_detections,
                    is_custom=True
                )

                last_snack_detection_time = time.monotonic()

        run_general = frame_number % DETECTION_INTERVAL == 0
        run_custom = snack_detection_enabled and (
            frame_number % SNACK_DETECTION_INTERVAL == 0
        )

        if detection_future is None and (run_general or run_custom):
            detection_future = detection_executor.submit(
                run_detection,
                detector,
                small_frame.copy(),
                run_general,
                run_custom
            )

        if (
            not snack_detection_enabled
            or
            last_snack_detection_time is not None
            and time.monotonic() - last_snack_detection_time
            >= OBJECT_DETECTION_STALE_SECONDS
        ):
            snack_detections = []
            custom_confirmations.clear()
            if not snack_detection_enabled:
                last_snack_detection_time = None

        alert_detections = []
        for detection in prohibited_detections:
            category = get_restricted_category(detection["class_name"])
            if category and is_confirmed_detection(
                detection,
                category,
                general_confirmations
            ):
                alert_detections.append((category, detection))

        for detection in snack_detections:
            category = get_restricted_category(
                detection["class_name"],
                is_custom=True
            )
            if category and is_confirmed_detection(
                detection,
                category,
                custom_confirmations,
                is_custom=True
            ):
                alert_detections.append((category, detection))

        now = time.monotonic()
        if alert_detections:
            if (
                last_restricted_object_seen_time is None
                or now - last_restricted_object_seen_time
                >= OBJECT_PRESENCE_GRACE_SECONDS
            ):
                last_alert_times.clear()
                last_object_telegram_time = None
            last_restricted_object_seen_time = now
        elif (
            last_restricted_object_seen_time is not None
            and now - last_restricted_object_seen_time
            >= OBJECT_PRESENCE_GRACE_SECONDS
        ):
            last_alert_times.clear()
            last_object_telegram_time = None
            last_restricted_object_seen_time = None

        handle_restricted_object_alert(
            frame,
            small_frame.shape,
            alert_detections,
            last_alert_times,
            alert_worker
        )

        if alert_detections:
            if (
                last_object_telegram_time is None
                or now - last_object_telegram_time >= ALERT_REPEAT_SECONDS
            ) and alert_delivery_future is None:
                alert_delivery_future = background_executor.submit(
                    deliver_object_alert,
                    frame.copy(),
                    small_frame.shape,
                    list(alert_detections)
                )
                last_object_telegram_time = now

    # ========================================================
    # DRAW PERSONS
    # ========================================================

        for detection in person_detections:

            x1 = detection["x1"]
            y1 = detection["y1"]
            x2 = detection["x2"]
            y2 = detection["y2"]

            cv2.rectangle(
                small_frame,
                (x1, y1),
                (x2, y2),
                (0, 255, 0),
                2
            )

            cv2.putText(
                small_frame,
                "General: person",
                (
                    x1,
                    max(y1 - 10, 20)
                ),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 255, 0),
                2
            )

    # ========================================================
    # DRAW RESTRICTED AREA
    # ========================================================

        if detection_roi:

            x = detection_roi["x"]
            y = detection_roi["y"]
            w = detection_roi["width"]
            h = detection_roi["height"]

            cv2.rectangle(
                small_frame,
                (x, y),
                (x + w, y + h),
                (0, 0, 255),
                3
            )

            cv2.putText(
                small_frame,
                "RESTRICTED AREA",
                (
                    x,
                    max(y - 10, 25)
                ),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                (0, 0, 255),
                2
            )

    # ========================================================
    # DRAW PROHIBITED OBJECTS
    # ========================================================

        for detection in prohibited_detections:

            x1 = detection["x1"]
            y1 = detection["y1"]
            x2 = detection["x2"]
            y2 = detection["y2"]

            name = detection["class_name"]
            category = get_restricted_category(name)
            label = (
                "ALERT"
                if category and is_confirmed_detection(
                    detection,
                    category,
                    general_confirmations
                )
                else "VERIFYING"
            )

            cv2.rectangle(
                small_frame,
                (x1, y1),
                (x2, y2),
                (0, 0, 255),
                3
            )

            cv2.putText(
                small_frame,
                f"{label}",
                (
                    x1,
                    max(y1 - 10, 20)
                ),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (0, 0, 255),
                2
            )

        for detection in snack_detections:

            x1 = detection["x1"]
            y1 = detection["y1"]
            x2 = detection["x2"]
            y2 = detection["y2"]
            name = detection["class_name"]
            category = get_restricted_category(name, is_custom=True)
            label = (
                "ALERT"
                if category and is_confirmed_detection(
                    detection,
                    category,
                    custom_confirmations,
                    is_custom=True
                )
                else "VERIFYING"
            )

            cv2.rectangle(
                small_frame,
                (x1, y1),
                (x2, y2),
                (255, 0, 255),
                2
            )

            cv2.putText(
                small_frame,
                f"{label}",
                (x1, max(y1 - 10, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6,
                (255, 0, 255),
                2
            )

    # ========================================================
    # WARNING: OBJECT
    # ========================================================

        if alert_detections:

            cv2.putText(
                small_frame,
                "LAB ALERT",
                (10, 110),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 0, 255),
                2
            )

    # ========================================================
    # PEOPLE COUNT
    # ========================================================

        cv2.rectangle(
            small_frame,
            (10, 10),
            (240, 65),
            (0, 0, 0),
            -1
        )

        cv2.putText(
            small_frame,
            f"PERSONS: {person_count}",
            (20, 48),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.9,
            (0, 255, 0),
            2
        )

    # ========================================================
    # FPS
    # ========================================================

        current_time = time.time()

        if current_time - previous_time >= 1:

            fps = fps_frames / (
                current_time - previous_time
            )

            fps_frames = 0
            previous_time = current_time

        cv2.putText(
            small_frame,
            f"FPS: {fps:.1f}",
            (10, 180),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2
        )

        cv2.putText(
            small_frame,
            f"Snack: {'ON' if snack_detection_enabled else 'OFF'} (S)  R=ROI  Q=Quit",
            (
                10,
                small_frame.shape[0] - 15
            ),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6,
            (255, 255, 255),
            2
        )

    # ========================================================
    # DISPLAY
    # ========================================================

        cv2.imshow(
            WINDOW_NAME,
            small_frame
        )

        key = cv2.waitKey(1) & 0xFF

        if key == ord("s") or key == ord("S"):
            snack_detection_enabled = not snack_detection_enabled
            snack_detections = []
            last_snack_detection_time = None
            custom_confirmations.clear()
            print(
                "Snack detection "
                f"{'enabled' if snack_detection_enabled else 'disabled'}."
            )

    # ========================================================
    # R = RESTRICTED AREA
    # ========================================================

        if key == ord("r") or key == ord("R"):

            selected = select_restricted_area(
                frame.copy()
            )

            if selected:

                restricted_area = selected
                snack_detections = []
                custom_confirmations.clear()

                save_restricted_area(
                    restricted_area
                )

                print(
                    "Restricted area updated."
                )

    # ========================================================
    # Q = QUIT
    # ========================================================

        if key == ord("q") or key == ord("Q"):

            break

    # ========================================================
    # CLEANUP
    # ========================================================

    camera_config_watcher.stop()
    camera.release()
    detection_executor.shutdown(wait=False, cancel_futures=True)
    background_executor.shutdown(wait=False, cancel_futures=True)
    alert_worker.close()

    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
