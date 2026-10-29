import base64
import cv2
import hmac
import ipaddress
import numpy as np
import os
from pathlib import Path
import requests
import threading
import time
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from bson import ObjectId

from flask import (
    Flask,
    Response,
    jsonify,
    render_template,
    request,
    send_from_directory,
    stream_with_context,
    url_for
)

from database.mongodb import (
    delete_alert_event,
    delete_expired_alert_events,
    delete_authorized_user,
    get_all_authorized_users,
    get_camera,
    get_enabled_cameras,
    get_live_people_count,
    get_admin_display_name,
    get_object_event_by_id,
    get_unauthorized_event_by_id,
    get_recent_object_events,
    get_recent_unauthorized_events,
    save_camera,
    save_admin_display_name
)
from cameras.config_watcher import normalize_camera_stream_url
from voice_demo.app import voice_demo


app = Flask(__name__)
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.register_blueprint(voice_demo, url_prefix="/voice")
PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")
PC_MONITOR_SERVER_URL = os.getenv(
    "PC_MONITOR_SERVER_URL",
    "http://127.0.0.1:5001"
).rstrip("/")
VOICE_ANNOUNCEMENT_API_KEY = os.getenv(
    "LABGUARD_ANNOUNCEMENT_API_KEY",
    ""
).strip()

processor = None
processor_lock = threading.Lock()
voice_alert_worker = None
voice_alert_worker_lock = threading.Lock()

CAMERA_DEFINITIONS = (
    ("CAM01", "Face Detection Camera", "face"),
    ("CAM02", "Object + Chair Detection Camera", "object_chair")
)
LIVE_PEOPLE_COUNT_TIMEOUT_SECONDS = 5
ALERT_DATA_RETENTION_DAYS = 30
ALERT_DATA_CLEANUP_INTERVAL_SECONDS = 6 * 60 * 60


def resolve_snapshot_path(snapshot_value, snapshot_kind):
    """Resolve current and legacy snapshot paths within their allowed folder."""
    if not snapshot_value:
        return None

    snapshot_directory = (
        PROJECT_ROOT / "snapshots" / snapshot_kind
    ).resolve()
    stored_path = str(snapshot_value).strip()
    if not stored_path:
        return None

    candidate = Path(stored_path)
    if not candidate.is_absolute():
        candidate = PROJECT_ROOT / candidate

    try:
        resolved_candidate = candidate.resolve()
        if (
            resolved_candidate.is_relative_to(snapshot_directory)
            and resolved_candidate.is_file()
        ):
            return resolved_candidate
    except (OSError, RuntimeError, ValueError):
        pass

    # Older event records may contain an absolute path from another machine,
    # or only a filename. Recover the file by basename in the correct folder.
    filename = Path(stored_path.replace("\\", "/")).name
    if not filename or filename in {".", ".."}:
        return None

    try:
        fallback = (snapshot_directory / filename).resolve()
        if fallback.parent == snapshot_directory and fallback.is_file():
            return fallback
    except (OSError, RuntimeError, ValueError):
        pass

    return None


def cleanup_expired_alert_data():
    cutoff = datetime.now(timezone.utc) - timedelta(
        days=ALERT_DATA_RETENTION_DAYS
    )
    cutoff_timestamp = cutoff.timestamp()
    image_count = 0

    for directory in (
        PROJECT_ROOT / "snapshots" / "unauthorized",
        PROJECT_ROOT / "snapshots" / "objects"
    ):
        if not directory.is_dir():
            continue

        for snapshot in directory.iterdir():
            if not snapshot.is_file() or snapshot.suffix.lower() not in {
                ".jpg", ".jpeg", ".png", ".webp"
            }:
                continue

            try:
                if snapshot.stat().st_mtime < cutoff_timestamp:
                    snapshot.unlink()
                    image_count += 1
            except OSError as error:
                print(f"Could not remove expired alert image {snapshot.name}:", error)

    event_count = delete_expired_alert_events(cutoff)
    print(
        f"Alert retention removed {image_count} old images and "
        f"{event_count} old event records."
    )


def alert_data_retention_worker():
    while True:
        try:
            cleanup_expired_alert_data()
        except Exception as error:
            print("Alert retention cleanup failed:", repr(error))

        time.sleep(ALERT_DATA_CLEANUP_INTERVAL_SECONDS)


@app.route("/api/pc-status")
def pc_status_api():
    try:
        response = requests.get(
            f"{PC_MONITOR_SERVER_URL}/status",
            timeout=3
        )
        response.raise_for_status()
        return jsonify(response.json())
    except (requests.RequestException, ValueError) as e:
        print("PC monitoring status error:", repr(e))
        return jsonify({
            "error": "PC monitoring server unavailable"
        }), 502


@app.route("/api/pc-heartbeat-info")
def pc_heartbeat_info_api():
    try:
        response = requests.get(
            f"{PC_MONITOR_SERVER_URL}/heartbeat-info",
            timeout=3
        )
        response.raise_for_status()
        return jsonify(response.json())
    except (requests.RequestException, ValueError) as e:
        print("PC heartbeat info error:", repr(e))
        return jsonify({
            "error": "PC monitoring server unavailable"
        }), 502


def get_voice_alert_worker():
    global voice_alert_worker

    if voice_alert_worker is None:
        with voice_alert_worker_lock:
            if voice_alert_worker is None:
                from cameras.cam02.audio_alert import AlertWorker

                voice_alert_worker = AlertWorker()

    return voice_alert_worker


def start_voice_demo():
    def preload_voice_model():
        try:
            from voice_demo.tts import load_voice

            load_voice()
            print("Voice demo model loaded.")
        except Exception as e:
            print("Could not preload voice demo model:", repr(e))

    print("Voice demo: http://127.0.0.1:5000/voice")
    threading.Thread(
        target=preload_voice_model,
        name="voice-demo-model",
        daemon=True
    ).start()


@app.route("/api/voice-announcement", methods=["POST"])
def voice_announcement_api():
    supplied_key = request.headers.get(
        "X-LabGuard-Announcement-Key",
        ""
    )
    has_valid_api_key = bool(VOICE_ANNOUNCEMENT_API_KEY) and hmac.compare_digest(
        supplied_key,
        VOICE_ANNOUNCEMENT_API_KEY
    )
    is_same_origin = request.headers.get("Origin", "").rstrip("/") == request.host_url.rstrip("/")
    if not (has_valid_api_key or is_same_origin):
        return jsonify({
            "success": False,
            "message": "Unauthorized."
        }), 401

    data = request.get_json(silent=True)
    message = data.get("message", "").strip() if isinstance(data, dict) else ""
    if not message or len(message) > 500:
        return jsonify({
            "success": False,
            "message": "Message must contain 1 to 500 characters."
        }), 400

    if os.name != "nt":
        return jsonify({
            "success": False,
            "message": "Voice announcements require Windows audio playback."
        }), 503

    try:
        get_voice_alert_worker().submit_speech(message)
    except Exception as e:
        print("Voice announcement error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not queue the voice announcement."
        }), 500

    return jsonify({
        "success": True,
        "message": "Voice announcement queued."
    }), 202


def get_enrollment_processor():
    global processor

    if processor is None:
        with processor_lock:
            if processor is None:
                from backend.enroll import EnrollmentProcessor

                processor = EnrollmentProcessor()

    return processor


def get_camera_page_data():
    stored_cameras = {
        camera.get("camera_id"): camera
        for camera in get_enabled_cameras()
    }

    return [
        {
            "camera_id": camera_id,
            "label": label,
            "type": camera_type,
            "ip": stored_cameras.get(camera_id, {}).get("ip", ""),
            "url": stored_cameras.get(camera_id, {}).get("url", ""),
            "enabled": camera_id in stored_cameras
        }
        for camera_id, label, camera_type in CAMERA_DEFINITIONS
    ]


@app.route("/api/live-people-count")
def live_people_count_api():
    try:
        status = get_live_people_count("CAM02")
    except Exception as e:
        print("Live people count API error:", repr(e))
        return jsonify({
            "available": False,
            "count": None,
            "camera_id": "CAM02"
        }), 503

    updated_at = status.get("updated_at") if status else None
    if not isinstance(updated_at, datetime):
        return jsonify({
            "available": False,
            "count": None,
            "camera_id": "CAM02"
        })

    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - updated_at).total_seconds()
    if age_seconds < 0 or age_seconds > LIVE_PEOPLE_COUNT_TIMEOUT_SECONDS:
        return jsonify({
            "available": False,
            "count": None,
            "camera_id": "CAM02",
            "updated_at": updated_at.isoformat()
        })

    return jsonify({
        "available": True,
        "count": int(status.get("person_count", 0)),
        "camera_id": "CAM02",
        "updated_at": updated_at.isoformat()
    })


@app.route("/")
def dashboard_page():
    return render_template("index.html")


@app.route("/camera-stream/<camera_id>")
def camera_stream(camera_id):
    if camera_id not in {camera[0] for camera in CAMERA_DEFINITIONS}:
        return jsonify({"error": "Unknown camera."}), 404

    try:
        camera = get_camera(camera_id)
    except Exception as e:
        print("Camera stream config error:", repr(e))
        return jsonify({"error": "Could not load camera settings."}), 503

    try:
        camera_ip = str(ipaddress.IPv4Address(camera.get("ip", "").strip())) if camera else ""
    except ipaddress.AddressValueError:
        camera_ip = ""

    if not camera_ip:
        return jsonify({"error": "Camera is not configured."}), 404

    stream_url = normalize_camera_stream_url(f"http://{camera_ip}:8080")

    camera_session = requests.Session()
    camera_session.trust_env = False
    upstream = None
    try:
        upstream = camera_session.get(
            stream_url,
            stream=True,
            timeout=(5, 5)
        )
        upstream.raise_for_status()
        chunks = upstream.iter_content(chunk_size=16384)
        first_chunk = next(chunks)
    except (requests.RequestException, StopIteration) as e:
        if upstream is not None:
            upstream.close()
        camera_session.close()
        print(f"{camera_id} stream connection error:", repr(e))
        return jsonify({"error": "Could not connect to the camera stream."}), 503

    def generate_frames():
        try:
            yield first_chunk
            for chunk in chunks:
                if chunk:
                    yield chunk
        finally:
            upstream.close()
            camera_session.close()

    return Response(
        stream_with_context(generate_frames()),
        content_type=upstream.headers.get(
            "Content-Type",
            "multipart/x-mixed-replace; boundary=frame"
        ),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate"}
    )


@app.route("/api/cameras", methods=["GET", "PUT"])
def cameras_api():
    if request.method == "GET":
        try:
            return jsonify(get_camera_page_data())
        except Exception as e:
            print("Camera list API error:", repr(e))
            return jsonify({
                "success": False,
                "message": "Could not load cameras from MongoDB."
            }), 500

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "message": "Camera settings are required."
        }), 400

    camera_ips = {
        "CAM01": str(data.get("cam1Ip", "")).strip(),
        "CAM02": str(data.get("cam2Ip", "")).strip()
    }
    if not all(camera_ips.values()):
        return jsonify({
            "success": False,
            "message": "Both camera IP addresses are required."
        }), 400

    try:
        for camera_id, _label, camera_type in CAMERA_DEFINITIONS:
            ip = camera_ips[camera_id]
            save_camera(camera_id, ip, f"http://{ip}:8080", camera_type)
    except Exception as e:
        print("Camera save API error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not save the camera to MongoDB."
        }), 500

    return jsonify({
        "success": True,
        "message": "Camera settings saved. Monitoring starts automatically when the camera is reachable."
    })


def serialize_event_records(events):
    records = []
    for event in events:
        timestamp = event.get("timestamp")
        if isinstance(timestamp, datetime):
            timestamp = (
                timestamp.replace(tzinfo=timezone.utc)
                if timestamp.tzinfo is None
                else timestamp.astimezone(timezone.utc)
            )
            timestamp = timestamp.isoformat().replace("+00:00", "Z")
        elif hasattr(timestamp, "isoformat"):
            timestamp = timestamp.isoformat()

        record = {
            "id": str(event.get("_id", "")),
            "timestamp": timestamp,
            "camera_id": event.get("camera_id", ""),
            "detection_count": event.get("detection_count", 0),
            "similarity": event.get("similarity"),
            "detections": event.get("detections", [])
        }
        if event.get("status") == "unauthorized" and event.get("snapshot"):
            record["image_url"] = url_for(
                "unauthorized_event_image",
                event_id=record["id"]
            )
        elif event.get("status") == "restricted_object" and event.get("snapshot"):
            record["image_url"] = url_for(
                "restricted_object_event_image",
                event_id=record["id"]
            )
        records.append(record)
    return records


@app.route("/api/authorized-users")
def authorized_users_api():
    try:
        users = get_all_authorized_users()
        return jsonify([
            {
                "id": str(user.get("_id", "")),
                "username": user.get("username") or user.get("name", ""),
                "department": user.get("department", ""),
                "type": user.get(
                    "type",
                    "staff" if user.get("year", "").lower() == "staff" else "student"
                ),
                "year": user.get("year", "")
            }
            for user in users
        ])
    except Exception as e:
        print("Authorized user API error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not load authorized users from MongoDB."
        }), 500


@app.route("/api/admin-profile", methods=["GET"])
def admin_profile_api():
    try:
        return jsonify({"name": get_admin_display_name()})
    except Exception as e:
        print("Admin profile load error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not load the administrator name."
        }), 500


@app.route("/api/admin-profile", methods=["PUT"])
def update_admin_profile_api():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({
            "success": False,
            "message": "Enter an administrator name."
        }), 400

    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        return jsonify({
            "success": False,
            "message": "Enter an administrator name."
        }), 400

    name = name.strip()
    if len(name) > 60:
        return jsonify({
            "success": False,
            "message": "Name must be 60 characters or fewer."
        }), 400

    try:
        save_admin_display_name(name)
        return jsonify({"success": True, "name": name})
    except Exception as e:
        print("Admin profile save error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not save the administrator name."
        }), 500


@app.route("/api/authorized-users/<user_id>", methods=["DELETE"])
def delete_authorized_user_api(user_id):
    if not ObjectId.is_valid(user_id):
        return jsonify({
            "success": False,
            "message": "Invalid user ID."
        }), 400

    try:
        deleted_count = delete_authorized_user(ObjectId(user_id))
        if not deleted_count:
            return jsonify({
                "success": False,
                "message": "Authorized user not found."
            }), 404

        return jsonify({
            "success": True,
            "message": "Authorized user deleted."
        })
    except Exception as e:
        print("Authorized user delete error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not delete authorized user from MongoDB."
        }), 500


@app.route("/api/alerts/unauthorized")
def unauthorized_events_api():
    try:
        events = get_recent_unauthorized_events(limit=100)
        return jsonify(serialize_event_records(events))
    except Exception as e:
        print("Unauthorized event API error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not load unauthorized-entry events."
        }), 500


@app.route("/api/alerts/unauthorized/<event_id>/image")
def unauthorized_event_image(event_id):
    if not ObjectId.is_valid(event_id):
        return jsonify({"message": "Unauthorized snapshot not found."}), 404

    try:
        event = get_unauthorized_event_by_id(ObjectId(event_id))
        if not event or not event.get("snapshot"):
            return jsonify({"message": "Unauthorized snapshot not found."}), 404

        snapshot_path = resolve_snapshot_path(
            event["snapshot"], "unauthorized"
        )
        if snapshot_path is None:
            return jsonify({"message": "Unauthorized snapshot not found."}), 404

        return send_from_directory(
            snapshot_path.parent,
            snapshot_path.name,
            mimetype="image/jpeg"
        )
    except Exception as e:
        print("Unauthorized snapshot error:", repr(e))
        return jsonify({
            "message": "Could not load unauthorized snapshot."
        }), 500


@app.route("/api/alerts/restricted-objects")
def restricted_object_events_api():
    try:
        events = get_recent_object_events(limit=100)
        return jsonify(serialize_event_records(events))
    except Exception as e:
        print("Restricted object API error:", repr(e))
        return jsonify({
            "success": False,
            "message": "Could not load restricted-object events."
        }), 500


@app.route("/api/alerts/<event_type>/<event_id>", methods=["DELETE"])
def delete_alert_event_api(event_type, event_id):
    if event_type not in {"unauthorized", "restricted-objects"}:
        return jsonify({"success": False, "message": "Unknown alert type."}), 404
    if not ObjectId.is_valid(event_id):
        return jsonify({"success": False, "message": "Invalid event ID."}), 400

    try:
        object_id = ObjectId(event_id)
        event = (
            get_unauthorized_event_by_id(object_id)
            if event_type == "unauthorized"
            else get_object_event_by_id(object_id)
        )
        if not event:
            return jsonify({"success": False, "message": "Alert record not found."}), 404

        deleted_count = delete_alert_event(event_type, object_id)
        if not deleted_count:
            return jsonify({"success": False, "message": "Alert record not found."}), 404

        snapshot = event.get("snapshot")
        if snapshot:
            snapshot_path = resolve_snapshot_path(
                snapshot,
                "unauthorized" if event_type == "unauthorized" else "objects"
            )
        else:
            snapshot_path = None
        if snapshot_path is not None:
            try:
                snapshot_path.unlink()
            except OSError as error:
                print("Could not remove deleted alert image:", repr(error))

        return jsonify({"success": True, "message": "Alert record and image deleted."})
    except Exception as error:
        print("Alert delete error:", repr(error))
        return jsonify({"success": False, "message": "Could not delete alert record."}), 500


@app.route("/api/alerts/restricted-objects/<event_id>/image")
def restricted_object_event_image(event_id):
    if not ObjectId.is_valid(event_id):
        return jsonify({"message": "Restricted-object snapshot not found."}), 404

    try:
        event = get_object_event_by_id(ObjectId(event_id))
        if not event or not event.get("snapshot"):
            return jsonify({"message": "Restricted-object snapshot not found."}), 404

        snapshot_path = resolve_snapshot_path(
            event["snapshot"], "objects"
        )
        if snapshot_path is None:
            return jsonify({"message": "Restricted-object snapshot not found."}), 404

        return send_from_directory(
            snapshot_path.parent,
            snapshot_path.name,
            mimetype="image/jpeg"
        )
    except Exception as e:
        print("Restricted-object snapshot error:", repr(e))
        return jsonify({
            "message": "Could not load restricted-object snapshot."
        }), 500


@app.route("/api/enroll", methods=["POST"])
def enroll():

    try:
        data = request.get_json()

        if not data:
            return jsonify({
                "success": False,
                "message": "No enrollment data received."
            }), 400

        username = data.get("username", "").strip()
        department = data.get("department", "").strip()
        user_type = data.get("type", "").strip().lower()
        year = data.get("year", "").strip()

        images_by_position = data.get(
            "images",
            {}
        )

        # ----------------------------------------------------
        # Validate user information
        # ----------------------------------------------------

        if not username:
            return jsonify({
                "success": False,
                "message": "Username is required."
            }), 400

        if not department:
            return jsonify({
                "success": False,
                "message": "Department is required."
            }), 400

        if user_type not in ("student", "staff"):
            return jsonify({
                "success": False,
                "message": "User type must be student or staff."
            }), 400

        # ----------------------------------------------------
        # Decode browser images
        # ----------------------------------------------------

        decoded_images = {}

        positions = [
            "center",
            "left",
            "right",
            "up",
            "down"
        ]

        for position in positions:

            encoded_images = images_by_position.get(
                position,
                []
            )

            if not encoded_images:
                return jsonify({
                    "success": False,
                    "message": (
                        f"No images received for "
                        f"{position}."
                    )
                }), 400

            decoded_images[position] = []

            for encoded_image in encoded_images:

                # Remove data URL prefix
                if "," in encoded_image:
                    encoded_image = encoded_image.split(
                        ",",
                        1
                    )[1]

                image_bytes = base64.b64decode(
                    encoded_image
                )

                image_array = np.frombuffer(
                    image_bytes,
                    dtype=np.uint8
                )

                image = cv2.imdecode(
                    image_array,
                    cv2.IMREAD_COLOR
                )

                if image is None:
                    continue

                decoded_images[position].append(
                    image
                )

        # ----------------------------------------------------
        # Generate embeddings and register user
        # ----------------------------------------------------

        success, result = get_enrollment_processor().register_user(
            username=username,
            department=department,
            user_type=user_type,
            year=year,
            images_by_position=decoded_images
        )

        if not success:

            return jsonify({
                "success": False,
                "message": result
            }), 400

        return jsonify({
            "success": True,
            "message": "User enrolled successfully.",
            "mongo_id": result
        })

    except Exception as e:

        print(
            "Enrollment error:",
            repr(e)
        )

        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


if __name__ == "__main__":

    start_voice_demo()
    threading.Thread(
        target=alert_data_retention_worker,
        name="alert-data-retention",
        daemon=True
    ).start()

    print("=" * 60)
    print("LABGUARD ENROLLMENT SERVER")
    print("=" * 60)

    print()
    print(
        "Open: http://127.0.0.1:5000"
    )

    print(
        "Or from another device on the network:"
    )

    print(
        "http://YOUR-PC-IP:5000"
    )

    print()

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=False,
        threaded=True
    )
