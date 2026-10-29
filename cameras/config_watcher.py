import threading
import time

from database.mongodb import get_camera


CAMERA_CONFIG_REFRESH_SECONDS = 3


def normalize_camera_stream_url(url):
    if not isinstance(url, str):
        return ""

    url = url.strip().rstrip("/")
    if not url:
        return ""

    return url if url.endswith("/video") else f"{url}/video"


def wait_for_camera_config(camera_id, retry_seconds=5):
    """Wait until an enabled camera has a usable saved stream URL."""
    last_state = None
    while True:
        try:
            camera = get_camera(camera_id)
            stream_url = normalize_camera_stream_url(
                camera.get("url") if camera else None
            )
            if camera and stream_url:
                return camera, stream_url
            state = "not configured or disabled"
        except Exception:
            state = "database unavailable"

        if state != last_state:
            print(
                f"{camera_id} monitoring is waiting for camera settings: {state}."
            )
            last_state = state
        time.sleep(retry_seconds)


class CameraConfigWatcher:

    def __init__(
        self,
        camera_id,
        initial_stream_url,
        on_url_change,
        interval=CAMERA_CONFIG_REFRESH_SECONDS
    ):
        self.camera_id = camera_id
        self.stream_url = initial_stream_url
        self.on_url_change = on_url_change
        self.interval = interval
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._watch,
            name=f"{camera_id.lower()}-config-watcher",
            daemon=True
        )
        self.last_error = None

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread.is_alive():
            self.thread.join(timeout=2)

    def _watch(self):
        while not self.stop_event.wait(self.interval):
            try:
                camera = get_camera(self.camera_id)
            except Exception as error:
                error_message = str(error)
                if error_message != self.last_error:
                    print(
                        f"Could not refresh {self.camera_id} camera config:",
                        error
                    )
                    self.last_error = error_message
                continue

            self.last_error = None
            if not camera:
                continue

            stream_url = normalize_camera_stream_url(camera.get("url"))
            if not stream_url or stream_url == self.stream_url:
                continue

            self.stream_url = stream_url
            print(
                f"{self.camera_id} camera URL changed; reconnecting."
            )
            self.on_url_change(stream_url)
