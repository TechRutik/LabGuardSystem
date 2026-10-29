import cv2
import os
import sys
import time
import threading
import queue
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
import numpy as np
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from uniface.detection import SCRFD
from uniface.recognition import ArcFace
from uniface.constants import SCRFDWeights
from database.mongodb import (
    get_all_authorized_users,
    save_unauthorized_event
)
from cameras.config_watcher import (
    CameraConfigWatcher,
    wait_for_camera_config
)

load_dotenv(PROJECT_ROOT / ".env")


# ============================================================
# CONFIGURATION
# ============================================================

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

# Evidence remains local to the detection module.
# Authorized face embeddings are now loaded from MongoDB.
EVIDENCE_DIR = os.path.join(SCRIPT_DIR, "evidence")
os.makedirs(EVIDENCE_DIR, exist_ok=True)
SNAPSHOT_DIR = os.path.join(
    PROJECT_ROOT,
    "snapshots",
    "unauthorized"
)


# ============================================================
# TELEGRAM
# ============================================================
# DO NOT put your real bot token in source code.
#
# Set these as environment variables:
#
# PowerShell:
# $env:LABGUARD_BOT_TOKEN="YOUR_NEW_TOKEN"
# $env:LABGUARD_CHAT_ID="YOUR_CHAT_ID"
#
# Then run:
# python detection.py
# ============================================================


TELEGRAM_BOT_TOKEN = os.getenv("LABGUARD_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("LABGUARD_CHAT_ID", "").strip()


# ============================================================
# FACE DETECTION
# ============================================================

DETECTION_CONFIDENCE = 0.40

# Start here.
# Tune this after observing real similarity values.
RECOGNITION_THRESHOLD = 0.55

# Avoid choosing an identity when the two best registered users
# have nearly indistinguishable scores.
RECOGNITION_MARGIN = 0.04

# A stronger threshold used for accepting a new identity.
STRONG_RECOGNITION_THRESHOLD = 0.61


# ============================================================
# AUTHORIZATION / TEMPORAL FILTERING
# ============================================================

# Number of good recognitions needed before declaring authorized.
AUTHORIZED_CONFIRM_FRAMES = 3

# Unknown person must remain unknown this many AI cycles.
UNAUTHORIZED_CONFIRM_FRAMES = 5

# If an already-authorized face temporarily becomes UNKNOWN,
# keep its identity for this amount of time.
IDENTITY_GRACE_SECONDS = 1.5

# If face disappears completely, keep its track temporarily.
TRACK_LOST_GRACE_SECONDS = 1.2

# Don't immediately switch an established identity.
IDENTITY_SWITCH_CONFIRMATIONS = 3


# ============================================================
# PERFORMANCE
# ============================================================

AI_WIDTH = 640
AI_HEIGHT = 360

# Recognition is expensive.
# Face detection happens on every AI frame.
# ArcFace recognition happens every N AI frames.
RECOGNITION_INTERVAL = 2
AUTHORIZED_RECOGNITION_INTERVAL = 6

EMBEDDING_REFRESH_INTERVAL = 30

# Maximum face size protection.
MAX_FACE_SIZE = 500

# Main AI loop target.
AI_LOOP_DELAY = 0.005
AI_TARGET_FPS = 15
BBOX_SMOOTHING = 0.65


# ============================================================
# TRACKING
# ============================================================

# Minimum IoU to associate current detection with old track.
TRACK_IOU_THRESHOLD = 0.25

# Maximum number of tracks.
MAX_TRACKS = 20


# ============================================================
# TELEGRAM
# ============================================================

UNAUTHORIZED_RESET_SECONDS = 3.0
UNAUTHORIZED_EVENT_COOLDOWN = 30

telegram_queue = queue.Queue(maxsize=10)

stop_telegram_worker = False

alert_lock = threading.Lock()


# ============================================================
# AUTHORIZED EMBEDDINGS
# ============================================================

authorized_embeddings = []


# ============================================================
# NORMALIZE EMBEDDING
# ============================================================

def normalize_embedding(embedding):

    if embedding is None:
        return None

    embedding = np.asarray(
        embedding,
        dtype=np.float32
    ).reshape(-1)

    norm = np.linalg.norm(embedding)

    if norm <= 0:
        return None

    return embedding / norm


# ============================================================
# LOAD AUTHORIZED EMBEDDINGS
# ============================================================

def load_authorized_embeddings():

    global authorized_embeddings

    new_authorized_embeddings = []

    print()
    print("=" * 60)
    print("LOADING AUTHORIZED EMBEDDINGS FROM MONGODB")
    print("=" * 60)

    try:
        users = get_all_authorized_users()
    except Exception as e:
        print()
        print("ERROR: Could not load MongoDB users.")
        print(e)
        return False

    if not users:
        print()
        print("ERROR: No authorized users found in MongoDB.")
        print("Register a user from the enrollment website first.")
        return False

    total_embeddings = 0

    for user in users:
        name = str(
            user.get("username")
            or user.get("name")
            or "UNKNOWN"
        )
        embeddings_by_position = user.get("embeddings", {})

        if not isinstance(embeddings_by_position, dict):
            print(f"WARNING: Invalid embeddings field for {name}.")
            continue

        user_count = 0

        for position, embedding_list in embeddings_by_position.items():
            if not isinstance(embedding_list, list):
                continue

            for embedding in embedding_list:
                emb = normalize_embedding(embedding)

                if emb is None:
                    continue

                # ArcFace embeddings generated by the current UniFace
                # pipeline are expected to be 512-dimensional.
                if emb.shape[0] != 512:
                    print(
                        f"WARNING: Skipping invalid embedding for "
                        f"{name} ({position}), dimension={emb.shape[0]}"
                    )
                    continue

                new_authorized_embeddings.append((name, emb))
                user_count += 1
                total_embeddings += 1

        print(f"Loaded: {name} ({user_count} embeddings)")

    if not new_authorized_embeddings:
        print()
        print("ERROR: No valid ArcFace embeddings found in MongoDB.")
        return False

    print()
    print(f"Authorized embeddings: {total_embeddings}")
    print("=" * 60)

    authorized_embeddings = new_authorized_embeddings

    return True


def refresh_authorized_embeddings(stop_event):
    while not stop_event.wait(EMBEDDING_REFRESH_INTERVAL):
        try:
            if not load_authorized_embeddings():
                print(
                    "WARNING: Embedding refresh failed; "
                    "keeping the previously loaded embeddings."
                )
        except Exception as error:
            print(
                "WARNING: Embedding refresh failed; "
                "keeping the previously loaded embeddings.",
                error
            )


# ============================================================
# FACE RECOGNITION
# ============================================================

def recognize_face(embedding):

    embedding = normalize_embedding(embedding)

    if embedding is None:

        return "UNKNOWN", 0.0

    similarities_by_name = {}

    for name, registered_embedding in authorized_embeddings:

        similarity = float(
            np.dot(
                embedding,
                registered_embedding
            )
        )

        similarities_by_name.setdefault(name, []).append(similarity)

    if not similarities_by_name:
        return "UNKNOWN", 0.0

    # Each user has several enrollment samples across different poses.
    # Average their three closest samples so one accidental high score
    # cannot decide the identity by itself.
    user_scores = [
        (
            name,
            float(np.mean(sorted(scores, reverse=True)[:3]))
        )
        for name, scores in similarities_by_name.items()
    ]
    user_scores.sort(key=lambda item: item[1], reverse=True)

    best_name, best_similarity = user_scores[0]
    second_best_similarity = (
        user_scores[1][1] if len(user_scores) > 1 else -1.0
    )

    if (
        best_similarity >= RECOGNITION_THRESHOLD
        and (
            len(user_scores) == 1
            or best_similarity - second_best_similarity
            >= RECOGNITION_MARGIN
        )
    ):
        return best_name, best_similarity

    return "UNKNOWN", best_similarity


# ============================================================
# IOU
# ============================================================

def calculate_iou(box_a, box_b):

    ax1, ay1, ax2, ay2 = box_a
    bx1, by1, bx2, by2 = box_b

    ix1 = max(ax1, bx1)
    iy1 = max(ay1, by1)

    ix2 = min(ax2, bx2)
    iy2 = min(ay2, by2)

    iw = max(0, ix2 - ix1)
    ih = max(0, iy2 - iy1)

    intersection = iw * ih

    area_a = max(0, ax2 - ax1) * max(0, ay2 - ay1)
    area_b = max(0, bx2 - bx1) * max(0, by2 - by1)

    union = area_a + area_b - intersection

    if union <= 0:
        return 0.0

    return intersection / union


# ============================================================
# FACE TRACK
# ============================================================

class FaceTrack:

    def __init__(
        self,
        track_id,
        bbox
    ):

        self.id = track_id

        self.bbox = bbox

        self.name = "UNKNOWN"

        self.similarity = 0.0

        self.status = "UNKNOWN"

        self.authorized_streak = 0

        self.unknown_streak = 0

        self.uncertain_since = None

        self.last_seen = time.time()

        self.last_recognition = 0.0

        self.last_good_identity = None

        self.identity_switch_candidate = None

        self.identity_switch_count = 0

        self.alert_sent = False

        self.ever_authorized = False

    def update_bbox(self, bbox):
        if self.bbox is not None:
            self.bbox = tuple(
                int(round(
                    old_value * (1.0 - BBOX_SMOOTHING)
                    + new_value * BBOX_SMOOTHING
                ))
                for old_value, new_value in zip(self.bbox, bbox)
            )
        else:
            self.bbox = bbox
        self.last_seen = time.time()

    def mark_authorized(
        self,
        name,
        similarity
    ):

        now = time.time()

        self.similarity = similarity

        # ----------------------------------------------------
        # Existing authorized identity
        # ----------------------------------------------------

        if self.ever_authorized:

            if name == self.name:

                self.authorized_streak += 1

                self.unknown_streak = 0

                self.uncertain_since = None

                self.status = "AUTHORIZED"

                self.last_good_identity = name

                self.last_recognition = now

                return

            # Different identity detected.
            # Don't switch immediately.
            if (
                self.identity_switch_candidate
                == name
            ):

                self.identity_switch_count += 1

            else:

                self.identity_switch_candidate = name
                self.identity_switch_count = 1

            if (
                self.identity_switch_count
                >= IDENTITY_SWITCH_CONFIRMATIONS
            ):

                self.name = name
                self.last_good_identity = name
                self.identity_switch_candidate = None
                self.identity_switch_count = 0

                self.authorized_streak = 1
                self.unknown_streak = 0
                self.status = "CHECKING"

            return

        # ----------------------------------------------------
        # New authorized identity
        # ----------------------------------------------------

        if self.name == name:

            self.authorized_streak += 1

        else:

            self.name = name
            self.authorized_streak = 1

        self.unknown_streak = 0

        self.uncertain_since = None

        self.last_recognition = now

        if (
            similarity
            >= STRONG_RECOGNITION_THRESHOLD
        ):

            self.authorized_streak += 1

        if (
            self.authorized_streak
            >= AUTHORIZED_CONFIRM_FRAMES
        ):

            self.status = "AUTHORIZED"

            self.ever_authorized = True

            self.last_good_identity = name

        else:

            self.status = "CHECKING"

    def mark_unknown(
        self,
        similarity
    ):

        now = time.time()

        self.similarity = similarity

        # ====================================================
        # IMPORTANT:
        # Already authorized person temporarily becomes
        # UNKNOWN because of hand/occlusion/poor angle.
        # DO NOT call them unauthorized immediately.
        # ====================================================

        if self.ever_authorized:

            if self.uncertain_since is None:

                self.uncertain_since = now

            self.unknown_streak += 1

            elapsed = (
                now
                - self.uncertain_since
            )

            if (
                elapsed
                < IDENTITY_GRACE_SECONDS
            ):

                self.status = "UNCERTAIN"

                return

            # Only after grace period can we consider
            # changing the state.
            if (
                self.unknown_streak
                >= UNAUTHORIZED_CONFIRM_FRAMES
            ):

                self.status = "UNAUTHORIZED"

            else:

                self.status = "UNCERTAIN"

            return

        # ====================================================
        # Never-authorized track
        # ====================================================

        self.unknown_streak += 1

        self.authorized_streak = 0

        if (
            self.unknown_streak
            >= UNAUTHORIZED_CONFIRM_FRAMES
        ):

            self.status = "UNAUTHORIZED"

        else:

            self.status = "CHECKING"

    def mark_missing(self):

        now = time.time()

        elapsed = (
            now
            - self.last_seen
        )

        if self.ever_authorized:

            if (
                elapsed
                <= TRACK_LOST_GRACE_SECONDS
            ):

                self.status = "FACE LOST"

            else:

                self.status = "LOST"

        else:

            if (
                elapsed
                <= TRACK_LOST_GRACE_SECONDS
            ):

                self.status = "CHECKING"

            else:

                self.status = "LOST"


# ============================================================
# TRACK MANAGER
# ============================================================

class FaceTracker:

    def __init__(self):

        self.tracks = []

        self.next_id = 1

    def create_track(
        self,
        bbox
    ):

        if len(self.tracks) >= MAX_TRACKS:

            return None

        track = FaceTrack(
            self.next_id,
            bbox
        )

        self.next_id += 1

        self.tracks.append(track)

        return track

    def update(
        self,
        detections
    ):

        now = time.time()

        matched_tracks = set()

        matched_detections = set()

        # ====================================================
        # Match existing tracks to detections
        # ====================================================

        pairs = []

        for ti, track in enumerate(self.tracks):

            for di, detection in enumerate(detections):

                iou = calculate_iou(
                    track.bbox,
                    detection["bbox"]
                )

                pairs.append(
                    (
                        iou,
                        ti,
                        di
                    )
                )

        # Highest IoU first.
        pairs.sort(
            reverse=True,
            key=lambda x: x[0]
        )

        for (
            iou,
            ti,
            di
        ) in pairs:

            if iou < TRACK_IOU_THRESHOLD:
                break

            if ti in matched_tracks:
                continue

            if di in matched_detections:
                continue

            track = self.tracks[ti]

            detection = detections[di]

            track.update_bbox(
                detection["bbox"]
            )

            matched_tracks.add(ti)

            matched_detections.add(di)

        # ====================================================
        # Create new tracks
        # ====================================================

        for di, detection in enumerate(detections):

            if di in matched_detections:
                continue

            track = self.create_track(
                detection["bbox"]
            )

            if track is None:
                continue

            matched_tracks.add(
                self.tracks.index(track)
            )

            matched_detections.add(di)

        # ====================================================
        # Remove old tracks
        # ====================================================

        remaining_tracks = []

        for track in self.tracks:

            elapsed = (
                now
                - track.last_seen
            )

            if (
                elapsed
                <= TRACK_LOST_GRACE_SECONDS
            ):

                remaining_tracks.append(track)

        self.tracks = remaining_tracks

        return self.tracks

    def match_detection(
        self,
        bbox
    ):

        best_track = None
        best_iou = 0.0

        for track in self.tracks:

            iou = calculate_iou(
                track.bbox,
                bbox
            )

            if iou > best_iou:

                best_iou = iou
                best_track = track

        if (
            best_track is not None
            and best_iou >= TRACK_IOU_THRESHOLD
        ):

            return best_track

        return None


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram_alert(
    image_path,
    similarity,
    track_id
):

    if not TELEGRAM_BOT_TOKEN:

        print(
            "Telegram token not configured."
        )

        return False

    if not TELEGRAM_CHAT_ID:

        print(
            "Telegram chat ID not configured."
        )

        return False

    url = (
        "https://api.telegram.org/bot"
        f"{TELEGRAM_BOT_TOKEN}"
        "/sendPhoto"
    )

    caption = (
        "🚨 LABGUARD ALERT\n\n"
        "UNAUTHORIZED ENTRY DETECTED\n"
        f"Track ID: {track_id}\n"
        f"Similarity: {similarity:.3f}\n"
        f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}"
    )

    try:

        with open(
            image_path,
            "rb"
        ) as photo:

            response = requests.post(
                url,
                data={
                    "chat_id": TELEGRAM_CHAT_ID,
                    "caption": caption
                },
                files={
                    "photo": photo
                },
                timeout=15
            )

        if response.ok:

            print(
                "Telegram alert sent successfully."
            )

            return True

        print(
            "Telegram error:",
            response.text
        )

        return False

    except Exception as e:

        print(
            "Telegram exception:",
            e
        )

        return False


# ============================================================
# TELEGRAM WORKER
# ============================================================

def telegram_worker():

    global stop_telegram_worker

    while not stop_telegram_worker:

        try:

            item = telegram_queue.get(
                timeout=0.5
            )

        except queue.Empty:

            continue

        if item is None:

            telegram_queue.task_done()

            break

        (
            image_path,
            similarity,
            track_id
        ) = item

        try:

            send_telegram_alert(
                image_path,
                similarity,
                track_id
            )

        except Exception as e:

            print(
                "Telegram worker error:",
                e
            )

        finally:

            telegram_queue.task_done()


# ============================================================
# SAVE UNAUTHORIZED IMAGE
# ============================================================

def save_unauthorized_image(
    frame,
    similarity,
    track_id
):

    timestamp = time.strftime(
        "%Y%m%d_%H%M%S"
    )

    milliseconds = int(
        (time.time() % 1) * 1000
    )

    filename = (
        f"unauthorized_"
        f"track{track_id}_"
        f"{timestamp}_"
        f"{milliseconds:03d}.jpg"
    )

    path = os.path.join(
        EVIDENCE_DIR,
        filename
    )

    try:

        success = cv2.imwrite(
            path,
            frame,
            [
                cv2.IMWRITE_JPEG_QUALITY,
                90
            ]
        )

    except Exception as e:

        print(
            "WARNING: Could not save evidence image:",
            e
        )

        return None

    if not success:

        print(
            "ERROR: Could not save evidence."
        )

        return None

    print()
    print("=" * 60)
    print("UNAUTHORIZED ENTRY")
    print("=" * 60)
    print(
        f"Track ID: {track_id}"
    )
    print(
        f"Similarity: {similarity:.3f}"
    )
    print(
        f"Saved: {path}"
    )
    print("=" * 60)

    return path


def save_unauthorized_snapshot(
    frame,
    track_id
):

    timestamp = time.strftime(
        "%Y%m%d_%H%M%S"
    )

    milliseconds = int(
        (time.time() % 1) * 1000
    )

    filename = (
        f"unauthorized_"
        f"track{track_id}_"
        f"{timestamp}_"
        f"{milliseconds:03d}.jpg"
    )

    path = os.path.join(
        SNAPSHOT_DIR,
        filename
    )

    try:

        os.makedirs(
            SNAPSHOT_DIR,
            exist_ok=True
        )

        success = cv2.imwrite(
            path,
            frame,
            [
                cv2.IMWRITE_JPEG_QUALITY,
                90
            ]
        )

    except Exception as e:

        print(
            "WARNING: Could not save unauthorized snapshot:",
            e
        )

        return None

    if not success:

        print(
            "WARNING: Could not save unauthorized snapshot."
        )

        return None

    return os.path.relpath(
        path,
        PROJECT_ROOT
    ).replace(os.sep, "/")


def process_unauthorized_event(frame, similarity, track_id):
    """Persist event evidence away from the camera display loop."""
    snapshot_path = save_unauthorized_snapshot(frame, track_id)
    if snapshot_path is not None:
        try:
            save_unauthorized_event(
                camera_id="LAB_CAM_01",
                similarity=similarity,
                snapshot_path=snapshot_path,
                detection_count=1
            )
        except Exception as error:
            print("WARNING: Could not save unauthorized event to MongoDB:", error)

    image_path = save_unauthorized_image(frame, similarity, track_id)
    if image_path is not None:
        try:
            telegram_queue.put_nowait((image_path, similarity, track_id))
        except queue.Full:
            print("Telegram queue full.")


# ============================================================
# CAMERA CAPTURE THREAD
# ============================================================

class CameraStream:

    def __init__(
        self,
        url
    ):

        self.url = url

        self.cap = None

        self.frame = None

        self.frame_id = 0

        self.lock = threading.Lock()

        self.running = False

        self.connected = False

        self.thread = None

        self.url_change_requested = threading.Event()

    def update_url(self, url):

        if url and url != self.url:

            self.url = url
            self.url_change_requested.set()

    def open(self):

        print()
        print(
            "Connecting to IP Webcam..."
        )

        if self.cap is not None:
            self.cap.release()

        self.cap = cv2.VideoCapture(
            self.url,
            cv2.CAP_FFMPEG
        )

        try:

            self.cap.set(
                cv2.CAP_PROP_BUFFERSIZE,
                1
            )

        except Exception:

            pass

        if not self.cap.isOpened():

            print(
                "ERROR: Cannot open camera."
            )

            self.cap.release()
            self.cap = None

            return False

        self.connected = True

        print(
            "Camera connected."
        )

        return True

    def start(self):

        while not self.open():

            print(
                "CAM01 unavailable; retrying in 5 seconds."
            )

            time.sleep(5)

        self.running = True

        self.thread = threading.Thread(
            target=self._reader,
            daemon=True
        )

        self.thread.start()

        return True

    def _reader(self):

        while self.running:

            if self.url_change_requested.is_set():

                self.url_change_requested.clear()
                self.connected = False

                with self.lock:

                    self.frame = None

                if self.cap is not None:

                    self.cap.release()
                    self.cap = None

                if not self.open():

                    time.sleep(1)

                continue

            if self.cap is None:

                if not self.open():

                    time.sleep(1)

                continue

            ret, frame = self.cap.read()

            if not ret or frame is None:

                self.connected = False

                with self.lock:

                    self.frame = None

                try:

                    self.cap.release()

                except Exception:

                    pass

                time.sleep(1)

                if not self.running:
                    break

                print(
                    "Camera reconnecting..."
                )

                if self.open():

                    self.connected = True

                continue

            # =================================================
            # IMPORTANT:
            # Always replace old frame.
            # Never build a large frame queue.
            # =================================================

            with self.lock:

                self.frame = frame
                self.frame_id += 1

            self.connected = True

    def get_frame(self):

        with self.lock:

            if self.frame is None:

                return None

            return self.frame.copy()

    def get_frame_with_id(self):
        with self.lock:
            if self.frame is None:
                return None, None
            return self.frame.copy(), self.frame_id

    def stop(self):

        self.running = False

        try:

            if self.cap is not None:

                self.cap.release()

        except Exception:

            pass

        if self.thread is not None:

            self.thread.join(
                timeout=2
            )


# ============================================================
# FPS COUNTER
# ============================================================

class FPSCounter:

    def __init__(self):

        self.last = time.time()

        self.frames = 0

        self.fps = 0.0

    def update(self):

        self.frames += 1

        now = time.time()

        elapsed = (
            now
            - self.last
        )

        if elapsed >= 1.0:

            self.fps = (
                self.frames
                / elapsed
            )

            self.frames = 0

            self.last = now

        return self.fps


# ============================================================
# SHARED AI STATE
# ============================================================

class SharedAIState:

    def __init__(self):

        self.lock = threading.Lock()

        self.results = []

        self.ai_fps = 0.0

        self.processing = False

        self.last_frame_time = 0.0


# ============================================================
# AI WORKER
# ============================================================

class AIWorker:

    def __init__(
        self,
        camera,
        shared_state
    ):

        self.camera = camera

        self.shared_state = shared_state

        self.running = False

        self.thread = None

        self.detector = None

        self.recognizer = None

        self.tracker = FaceTracker()

        self.frame_number = 0

        self.last_frame_id = None

        self.fps_counter = FPSCounter()

    def start(self):

        print()
        print(
            "Loading face detector..."
        )

        self.detector = SCRFD(
            model_name=SCRFDWeights.SCRFD_500M_KPS,
            confidence_threshold=DETECTION_CONFIDENCE,
            input_size=(640, 640)
        )

        print(
            "Loading ArcFace..."
        )

        self.recognizer = ArcFace()

        print(
            "Models loaded."
        )

        self.running = True

        self.thread = threading.Thread(
            target=self._worker,
            daemon=True
        )

        self.thread.start()

    def _worker(self):

        while self.running:

            loop_started = time.perf_counter()

            frame, frame_id = self.camera.get_frame_with_id()

            if frame is None:

                time.sleep(
                    AI_LOOP_DELAY
                )

                continue

            if frame_id == self.last_frame_id:
                time.sleep(AI_LOOP_DELAY)
                continue

            self.last_frame_id = frame_id

            self.frame_number += 1

            ai_frame = cv2.resize(
                frame,
                (
                    AI_WIDTH,
                    AI_HEIGHT
                ),
                interpolation=cv2.INTER_AREA
            )

            try:

                with self.shared_state.lock:

                    self.shared_state.processing = True

                # =============================================
                # FACE DETECTION
                # =============================================

                faces = self.detector.detect(
                    ai_frame
                )

                detections = []

                scale_x = (
                    frame.shape[1]
                    / AI_WIDTH
                )

                scale_y = (
                    frame.shape[0]
                    / AI_HEIGHT
                )

                for face in faces:

                    confidence = float(
                        face.confidence
                    )

                    if (
                        confidence
                        < DETECTION_CONFIDENCE
                    ):

                        continue

                    x1, y1, x2, y2 = [
                        int(v)
                        for v in face.bbox
                    ]

                    face_width = (
                        x2 - x1
                    )

                    face_height = (
                        y2 - y1
                    )

                    if (
                        face_width < 45
                        or face_height < 45
                    ):

                        continue

                    if (
                        face_width > MAX_FACE_SIZE
                        or face_height > MAX_FACE_SIZE
                    ):

                        pass

                    # =========================================
                    # SCALE BOX TO ORIGINAL FRAME
                    # =========================================

                    ox1 = int(
                        x1 * scale_x
                    )

                    oy1 = int(
                        y1 * scale_y
                    )

                    ox2 = int(
                        x2 * scale_x
                    )

                    oy2 = int(
                        y2 * scale_y
                    )

                    detections.append(
                        {
                            "bbox": (
                                ox1,
                                oy1,
                                ox2,
                                oy2
                            ),
                            "face": face
                        }
                    )

                # =============================================
                # UPDATE TRACKER
                # =============================================

                tracks_before = list(
                    self.tracker.tracks
                )

                self.tracker.update(
                    [
                        {
                            "bbox": d["bbox"]
                        }
                        for d in detections
                    ]
                )

                # =============================================
                # RECOGNITION
                # =============================================

                for detection in detections:

                    track = (
                        self.tracker.match_detection(
                            detection["bbox"]
                        )
                    )

                    if track is None:
                        continue

                    # =========================================
                    # Recognition only periodically
                    # =========================================

                    recognition_interval = (
                        AUTHORIZED_RECOGNITION_INTERVAL
                        if track.ever_authorized
                        else RECOGNITION_INTERVAL
                    )
                    if self.frame_number % recognition_interval != 0:

                        continue

                    face = detection["face"]

                    try:

                        embedding = (
                            self.recognizer
                            .get_normalized_embedding(
                                ai_frame,
                                face.landmarks
                            )
                        )

                    except Exception:

                        embedding = None

                    if embedding is None:

                        track.mark_unknown(
                            track.similarity
                        )

                        continue

                    name, similarity = (
                        recognize_face(
                            embedding
                        )
                    )

                    if name != "UNKNOWN":

                        track.mark_authorized(
                            name,
                            similarity
                        )

                    else:

                        track.mark_unknown(
                            similarity
                        )

                # =============================================
                # Build display results
                # =============================================

                results = []

                now = time.time()

                for track in self.tracker.tracks:

                    elapsed = (
                        now
                        - track.last_seen
                    )

                    # Don't display very old tracks.
                    if (
                        elapsed
                        > TRACK_LOST_GRACE_SECONDS
                    ):

                        continue

                    results.append(
                        {
                            "track_id": track.id,
                            "bbox": track.bbox,
                            "name": track.name,
                            "similarity": track.similarity,
                            "status": track.status,
                            "ever_authorized":
                                track.ever_authorized,
                            "alert_sent":
                                track.alert_sent
                        }
                    )

                ai_fps = (
                    self.fps_counter.update()
                )

                with self.shared_state.lock:

                    self.shared_state.results = results

                    self.shared_state.ai_fps = ai_fps

                    self.shared_state.processing = False

                    self.shared_state.last_frame_time = time.time()

            except Exception as e:

                print(
                    "AI error:",
                    e
                )

                with self.shared_state.lock:

                    self.shared_state.processing = False

            remaining = (1.0 / AI_TARGET_FPS) - (
                time.perf_counter() - loop_started
            )
            if remaining > 0:
                time.sleep(remaining)

    def stop(self):

        self.running = False

        if self.thread is not None:

            self.thread.join(
                timeout=2
            )


# ============================================================
# MAIN
# ============================================================

def main():

    global stop_telegram_worker

    # ========================================================
    # LOAD AUTHORIZED DATABASE
    # ========================================================

    while not load_authorized_embeddings():
        print(
            "Face monitoring is waiting for authorized users and valid "
            "face enrollments. Retrying in 10 seconds."
        )
        time.sleep(10)

    # ========================================================
    # CAMERA
    # ========================================================

    _camera_config, stream_url = wait_for_camera_config("CAM01")

    print(
        f"Using CAM01 stream URL from MongoDB: {stream_url}"
    )

    camera = CameraStream(
        stream_url
    )

    camera_config_watcher = CameraConfigWatcher(
        "CAM01",
        stream_url,
        camera.update_url
    )
    camera_config_watcher.start()

    if not camera.start():
        camera_config_watcher.stop()
        return

    # ========================================================
    # SHARED AI STATE
    # ========================================================

    shared_state = SharedAIState()

    # ========================================================
    # AI WORKER
    # ========================================================

    ai_worker = AIWorker(
        camera,
        shared_state
    )

    ai_worker.start()

    # ========================================================
    # TELEGRAM WORKER
    # ========================================================

    telegram_worker_thread = threading.Thread(
        target=telegram_worker,
        daemon=True
    )

    telegram_worker_thread.start()

    embedding_refresh_stop = threading.Event()
    embedding_refresh_thread = threading.Thread(
        target=refresh_authorized_embeddings,
        args=(embedding_refresh_stop,),
        name="authorized-embedding-refresh",
        daemon=True
    )
    embedding_refresh_thread.start()
    event_executor = ThreadPoolExecutor(max_workers=1)

    # ========================================================
    # DISPLAY
    # ========================================================

    window_name = (
        "LabGuard - Face Recognition"
    )

    cv2.namedWindow(
        window_name,
        cv2.WINDOW_NORMAL
    )

    display_fps = FPSCounter()

    # ========================================================
    # GLOBAL ALERT STATE
    # ========================================================

    last_unauthorized_seen = 0.0

    unauthorized_event_active = False

    last_unauthorized_event_time = 0.0

    try:

        while True:

            frame = camera.get_frame()

            if frame is None:

                time.sleep(0.01)

                continue

            # =================================================
            # GET AI RESULTS
            # =================================================

            with shared_state.lock:

                results = list(
                    shared_state.results
                )

                ai_fps = (
                    shared_state.ai_fps
                )

            current_time = time.time()

            any_confirmed_unauthorized = False

            # =================================================
            # DRAW TRACKS
            # =================================================

            for result in results:

                track_id = result[
                    "track_id"
                ]

                x1, y1, x2, y2 = result[
                    "bbox"
                ]

                name = result[
                    "name"
                ]

                similarity = result[
                    "similarity"
                ]

                status = result[
                    "status"
                ]

                ever_authorized = result[
                    "ever_authorized"
                ]

                # =============================================
                # AUTHORIZED
                # =============================================

                if status == "AUTHORIZED":

                    label = (
                        f"#{track_id} "
                        f"{name} | AUTHORIZED"
                    )

                    box_color = (
                        0,
                        255,
                        0
                    )

                # =============================================
                # TEMPORARILY OCCLUDED
                # =============================================

                elif status == "UNCERTAIN":

                    if name != "UNKNOWN":

                        label = (
                            f"#{track_id} "
                            f"{name} | UNCERTAIN"
                        )

                    else:

                        label = (
                            f"#{track_id} "
                            f"UNKNOWN | CHECKING"
                        )

                    # Yellow, NOT red.
                    box_color = (
                        0,
                        255,
                        255
                    )

                # =============================================
                # FACE LOST
                # =============================================

                elif status == "FACE LOST":

                    if name != "UNKNOWN":

                        label = (
                            f"#{track_id} "
                            f"{name} | FACE LOST"
                        )

                    else:

                        label = (
                            f"#{track_id} "
                            f"UNKNOWN | FACE LOST"
                        )

                    box_color = (
                        255,
                        255,
                        0
                    )

                # =============================================
                # CONFIRMED UNAUTHORIZED
                # =============================================

                elif status == "UNAUTHORIZED":

                    label = (
                        f"#{track_id} "
                        f"UNKNOWN | UNAUTHORIZED"
                    )

                    box_color = (
                        0,
                        0,
                        255
                    )

                    any_confirmed_unauthorized = True

                # =============================================
                # CHECKING
                # =============================================

                else:

                    if name != "UNKNOWN":

                        label = (
                            f"#{track_id} "
                            f"{name} | CHECKING"
                        )

                    else:

                        label = (
                            f"#{track_id} "
                            f"UNKNOWN | CHECKING"
                        )

                    box_color = (
                        0,
                        165,
                        255
                    )

                # =============================================
                # DRAW BOX
                # =============================================

                cv2.rectangle(
                    frame,
                    (x1, y1),
                    (x2, y2),
                    box_color,
                    3
                )

                # =============================================
                # LABEL
                # =============================================

                text_y = max(
                    30,
                    y1 - 10
                )

                cv2.putText(
                    frame,
                    label,
                    (x1, text_y),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.65,
                    box_color,
                    2,
                    cv2.LINE_AA
                )

                # =============================================
                # SIMILARITY
                # =============================================

                cv2.putText(
                    frame,
                    f"Similarity: {similarity:.3f}",
                    (
                        x1,
                        min(
                            frame.shape[0] - 10,
                            y2 + 25
                        )
                    ),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    box_color,
                    2,
                    cv2.LINE_AA
                )

            # =================================================
            # UNAUTHORIZED EVENT
            # =================================================

            if any_confirmed_unauthorized:

                last_unauthorized_seen = (
                    current_time
                )

                # Send only once per event, with a cooldown between events.
                if (
                    not unauthorized_event_active
                    and (
                        current_time
                        - last_unauthorized_event_time
                    ) >= UNAUTHORIZED_EVENT_COOLDOWN
                ):

                    unauthorized_event_active = True
                    last_unauthorized_event_time = current_time

                    # Find first confirmed unauthorized track.
                    alert_track = None

                    for result in results:

                        if (
                            result["status"]
                            == "UNAUTHORIZED"
                        ):

                            alert_track = result

                            break

                    if alert_track is not None:
                        event_executor.submit(
                            process_unauthorized_event,
                            frame.copy(),
                            alert_track["similarity"],
                            alert_track["track_id"]
                        )

            else:

                if (
                    unauthorized_event_active
                    and
                    (
                        current_time
                        - last_unauthorized_seen
                    )
                    >= UNAUTHORIZED_RESET_SECONDS
                ):

                    unauthorized_event_active = False

                    print()
                    print(
                        "Unauthorized event ended."
                    )

            # =================================================
            # PERFORMANCE
            # =================================================

            camera_fps = 0.0

            if camera.connected:

                camera_fps = 0.0

            display_rate = (
                display_fps.update()
            )

            cv2.putText(
                frame,
                f"Display: {display_rate:.1f} FPS",
                (20, 35),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                f"AI: {ai_fps:.1f} FPS",
                (20, 65),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 0),
                2
            )

            cv2.putText(
                frame,
                f"Faces: {len(results)}",
                (20, 95),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 0),
                2
            )

            # =================================================
            # ALERT DISPLAY
            # =================================================

            if unauthorized_event_active:

                cv2.putText(
                    frame,
                    "UNAUTHORIZED ALERT",
                    (20, 135),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.75,
                    (0, 0, 255),
                    2
                )

            # =================================================
            # DISPLAY
            # =================================================

            cv2.imshow(
                window_name,
                frame
            )

            key = cv2.waitKey(1) & 0xFF

            if key == ord("q"):

                break

    except KeyboardInterrupt:

        print()
        print(
            "Stopping LabGuard..."
        )

    finally:

        print()
        print(
            "Shutting down..."
        )

        # =====================================================
        # STOP AI
        # =====================================================

        embedding_refresh_stop.set()

        try:
            embedding_refresh_thread.join(timeout=1)
        except Exception:
            pass

        event_executor.shutdown(wait=False, cancel_futures=True)

        try:

            ai_worker.stop()

        except Exception:

            pass

        # =====================================================
        # STOP CAMERA
        # =====================================================

        camera_config_watcher.stop()

        try:

            camera.stop()

        except Exception:

            pass

        # =====================================================
        # STOP TELEGRAM
        # =====================================================

        stop_telegram_worker = True

        try:

            telegram_queue.put_nowait(
                None
            )

        except Exception:

            pass

        try:

            telegram_worker_thread.join(
                timeout=3
            )

        except Exception:

            pass

        cv2.destroyAllWindows()

        print(
            "LabGuard stopped."
        )


# ============================================================
# START
# ============================================================

if __name__ == "__main__":

    main()
