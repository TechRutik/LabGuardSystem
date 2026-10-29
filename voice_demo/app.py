from pathlib import Path
import threading
import time
import wave

from flask import Blueprint, Flask, jsonify, render_template, request

if __package__:
	from .tts import load_voice, synthesize_wav
else:
	from tts import load_voice, synthesize_wav


voice_demo = Blueprint("voice_demo", __name__, template_folder="templates")
app = Flask(__name__)

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_PATH = BASE_DIR / "output.wav"

_generation_lock = threading.Lock()
_playback_lock = threading.Lock()
_playback = {"status": "Ready", "error": None, "deadline": 0.0}


def set_playback(status, error=None, deadline=0.0):
	with _playback_lock:
		_playback.update(status=status, error=error, deadline=deadline)


@voice_demo.get("/")
def index():
	return render_template("index.html")


@voice_demo.post("/speak")
def speak():
	if not request.is_json:
		return jsonify(success=False, error="Invalid request. Send a JSON message."), 400

	payload = request.get_json(silent=True)
	text = payload.get("message") if isinstance(payload, dict) else None
	if not isinstance(text, str):
		return jsonify(success=False, error="Invalid request. A text message is required."), 400
	if not text.strip():
		return jsonify(success=False, error="Please enter a message before speaking."), 400

	if not _generation_lock.acquire(blocking=False):
		return jsonify(success=False, error="Speech is already being generated."), 409

	try:
		try:
			import winsound
		except ImportError:
			message = "Audio playback is available when the Flask server runs on Windows."
			set_playback("Error", message)
			return jsonify(success=False, error=message), 500

		winsound.PlaySound(None, 0)
		set_playback("Generating speech...")

		try:
			voice = load_voice()
		except FileNotFoundError as error:
			set_playback("Error", str(error))
			return jsonify(success=False, error=str(error)), 500
		except RuntimeError as error:
			set_playback("Error", str(error))
			return jsonify(success=False, error=str(error)), 500
		except Exception as error:
			message = f"Could not load the Piper model: {error}"
			set_playback("Error", message)
			return jsonify(success=False, error=message), 500

		try:
			with wave.open(str(OUTPUT_PATH), "wb") as wav_file:
				synthesize_wav(voice, text, wav_file)
		except Exception as error:
			message = f"Audio generation failed: {error}"
			set_playback("Error", message)
			return jsonify(success=False, error=message), 500

		try:
			with wave.open(str(OUTPUT_PATH), "rb") as wav_file:
				duration = wav_file.getnframes() / wav_file.getframerate()
			winsound.PlaySound(
				str(OUTPUT_PATH), winsound.SND_FILENAME | winsound.SND_ASYNC
			)
		except Exception as error:
			message = f"Audio playback failed: {error}"
			set_playback("Error", message)
			return jsonify(success=False, error=message), 500

		set_playback("Playing...", deadline=time.monotonic() + duration)
		return jsonify(success=True, status="Playing...", audio="output.wav")
	finally:
		_generation_lock.release()


@voice_demo.get("/status")
def status():
	with _playback_lock:
		if (
			_playback["status"] == "Playing..."
			and time.monotonic() >= _playback["deadline"]
		):
			_playback.update(status="Completed", error=None, deadline=0.0)
		return jsonify(
			status=_playback["status"],
			error=_playback["error"],
		)


@voice_demo.post("/stop")
def stop():
	try:
		import winsound

		winsound.PlaySound(None, 0)
	except ImportError:
		message = "Audio playback is available when the Flask server runs on Windows."
		set_playback("Error", message)
		return jsonify(success=False, error=message), 500
	except Exception as error:
		message = f"Could not stop audio playback: {error}"
		set_playback("Error", message)
		return jsonify(success=False, error=message), 500

	set_playback("Completed")
	return jsonify(success=True, status="Completed")


app.register_blueprint(voice_demo)


if __name__ == "__main__":
	app.run(debug=True)
