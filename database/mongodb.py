import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from pymongo import MongoClient


load_dotenv()


MONGODB_URI = os.getenv("MONGODB_URI")
DATABASE_NAME = os.getenv("MONGODB_DATABASE", "labguard")
COLLECTION_NAME = os.getenv("MONGODB_COLLECTION", "users")


if not MONGODB_URI:
    raise RuntimeError(
        "MONGODB_URI is missing from the .env file."
    )


client = MongoClient(
    MONGODB_URI,
    serverSelectionTimeoutMS=5000
)

db = client[DATABASE_NAME]
users_collection = db[COLLECTION_NAME]
unauthorized_events = db["unauthorized_events"]
object_events = db["object_events"]
cameras_collection = db["cameras"]
live_camera_status = db["live_camera_status"]
settings_collection = db["settings"]
ADMIN_PROFILE_SETTINGS_ID = "admin_profile"
DEFAULT_ADMIN_DISPLAY_NAME = "Rutik Ingle"


def test_connection():
    client.admin.command("ping")
    print("MongoDB connected successfully!")
    print(f"Database: {DATABASE_NAME}")
    print(f"Collection: {COLLECTION_NAME}")


def get_admin_display_name():
    settings = settings_collection.find_one(
        {"_id": ADMIN_PROFILE_SETTINGS_ID},
        {"admin_name": 1}
    )
    return (settings or {}).get("admin_name") or DEFAULT_ADMIN_DISPLAY_NAME


def save_admin_display_name(name):
    settings_collection.update_one(
        {"_id": ADMIN_PROFILE_SETTINGS_ID},
        {"$set": {"admin_name": name}},
        upsert=True
    )
    return name


def create_user(
    username,
    department,
    user_type,
    year,
    embeddings
):
    document = {
        "username": username,
        "department": department,
        "type": user_type,
        "year": year,
        "status": "authorized",
        "embeddings": embeddings
    }

    result = users_collection.insert_one(document)

    return result.inserted_id


def get_all_authorized_users():
    return list(
        users_collection.find(
            {"status": "authorized"}
        )
    )


def delete_authorized_user(user_id):
    result = users_collection.delete_one({
        "_id": user_id,
        "status": "authorized"
    })

    return result.deleted_count


def get_user_by_username(username):
    return users_collection.find_one(
        {"username": username}
    )


def save_unauthorized_event(
    camera_id,
    similarity,
    snapshot_path,
    detection_count=1
):
    event = {
        "timestamp": datetime.now(timezone.utc),
        "camera_id": camera_id,
        "status": "unauthorized",
        "similarity": float(similarity),
        "snapshot": snapshot_path,
        "detection_count": int(detection_count)
    }

    result = unauthorized_events.insert_one(event)

    print(
        f"Unauthorized event saved: {result.inserted_id}"
    )

    return result.inserted_id


def get_recent_unauthorized_events(limit=50):
    events = (
        unauthorized_events
        .find({})
        .sort("timestamp", -1)
        .limit(int(limit))
    )

    return list(events)


def get_unauthorized_event_by_id(event_id):
    return unauthorized_events.find_one({
        "_id": event_id,
        "status": "unauthorized"
    })


def save_object_event(
    camera_id,
    detections,
    snapshot_path
):
    event = {
        "timestamp": datetime.now(timezone.utc),
        "camera_id": camera_id,
        "status": "restricted_object",
        "detections": detections,
        "snapshot": snapshot_path,
        "detection_count": len(detections)
    }

    result = object_events.insert_one(event)

    print(f"Restricted object event saved: {result.inserted_id}")

    return result.inserted_id


def get_recent_object_events(limit=50):
    events = (
        object_events
        .find({})
        .sort("timestamp", -1)
        .limit(int(limit))
    )

    return list(events)


def get_object_event_by_id(event_id):
    return object_events.find_one({
        "_id": event_id,
        "status": "restricted_object"
    })


def delete_alert_event(event_type, event_id):
    collections = {
        "unauthorized": (unauthorized_events, "unauthorized"),
        "restricted-objects": (object_events, "restricted_object")
    }
    collection_and_status = collections.get(event_type)
    if collection_and_status is None:
        return 0

    collection, status = collection_and_status
    result = collection.delete_one({"_id": event_id, "status": status})
    return result.deleted_count


def delete_expired_alert_events(cutoff):
    query = {"timestamp": {"$lt": cutoff}}
    unauthorized_count = unauthorized_events.delete_many(query).deleted_count
    object_count = object_events.delete_many(query).deleted_count
    return unauthorized_count + object_count


def save_camera(camera_id, ip, url, camera_type):
    camera = {
        "camera_id": camera_id,
        "ip": ip,
        "url": url,
        "type": camera_type,
        "enabled": True
    }

    result = cameras_collection.update_one(
        {"camera_id": camera_id},
        {"$set": camera},
        upsert=True
    )

    return result.upserted_id or camera_id


def get_camera(camera_id):
    return cameras_collection.find_one({
        "camera_id": camera_id,
        "enabled": True
    })


def get_enabled_cameras():
    return list(
        cameras_collection.find({
            "enabled": True
        })
    )


def save_live_people_count(camera_id, person_count):
    if not isinstance(person_count, int) or person_count < 0:
        raise ValueError("Person count must be a non-negative integer.")

    updated_at = datetime.now(timezone.utc)
    live_camera_status.update_one(
        {"camera_id": camera_id},
        {
            "$set": {
                "person_count": person_count,
                "updated_at": updated_at
            }
        },
        upsert=True
    )
    return updated_at


def get_live_people_count(camera_id):
    return live_camera_status.find_one({"camera_id": camera_id})
