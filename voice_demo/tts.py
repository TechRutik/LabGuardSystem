from pathlib import Path
import os
import threading
import wave

import requests


BASE_DIR = Path(__file__).resolve().parent
# Indian-English voice model from NavGurukul AI Labs (Piper ONNX).
MODEL_PATH = BASE_DIR / "models" / (
    "en_IN-dataset=spicor-english-base=ljspeech-epochs=1089.onnx"
)
MODEL_CONFIG_PATH = Path(str(MODEL_PATH) + ".json")
# A modestly slower rate keeps spoken alerts clear and steady.
SPEECH_LENGTH_SCALE = 1.2
ELEVENLABS_DEFAULT_VOICE_ID = "4O1sYUnmtThcBoSBrri7"
ELEVENLABS_DEFAULT_MODEL_ID = "eleven_multilingual_v2"
ELEVENLABS_SAMPLE_RATE = 22050

_voice = None
_voice_lock = threading.Lock()


def load_voice():
    global _voice

    try:
        from piper import PiperVoice
    except ImportError as error:
        raise RuntimeError(
            "Piper is not installed. Run: pip install -r requirements.txt"
        ) from error

    if not MODEL_PATH.is_file() or not MODEL_CONFIG_PATH.is_file():
        raise FileNotFoundError(
            "Piper voice model is missing. Expected model files in "
            f"{MODEL_PATH.parent}."
        )

    if _voice is None:
        with _voice_lock:
            if _voice is None:
                _voice = PiperVoice.load(str(MODEL_PATH))

    return _voice


def synthesize_wav(voice, text, wav_file):
    from piper import SynthesisConfig

    return voice.synthesize_wav(
        text,
        wav_file,
        syn_config=SynthesisConfig(length_scale=SPEECH_LENGTH_SCALE)
    )


def elevenlabs_is_configured():
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR.parent / ".env", override=False)
    return bool(os.getenv("ELEVENLABS_API_KEY", "").strip())


def synthesize_elevenlabs_wav(text, wav_file):
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR.parent / ".env", override=False)
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY is not configured.")

    voice_id = os.getenv(
        "ELEVENLABS_VOICE_ID",
        ELEVENLABS_DEFAULT_VOICE_ID
    ).strip()
    model_id = os.getenv(
        "ELEVENLABS_MODEL_ID",
        ELEVENLABS_DEFAULT_MODEL_ID
    ).strip()
    response = requests.post(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
        params={"output_format": "pcm_22050"},
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json"
        },
        json={
            "text": text,
            "model_id": model_id,
            "voice_settings": {
                "stability": 0.72,
                "similarity_boost": 0.8,
                "style": 0.2,
                "use_speaker_boost": True
            }
        },
        timeout=(5, 30)
    )
    response.raise_for_status()

    with wave.open(wav_file, "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(ELEVENLABS_SAMPLE_RATE)
        output.writeframes(response.content)
