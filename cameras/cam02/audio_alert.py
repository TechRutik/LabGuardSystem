import os
import queue
import tempfile
import threading
import wave


class AlertWorker:

    def __init__(self):
        self.queue = queue.Queue()
        self.thread = threading.Thread(
            target=self._run,
            name="restricted-object-alerts",
            daemon=True
        )
        self.thread.start()

    def submit_speech(self, message):
        self.queue.put([message])

    def submit_messages(self, messages):
        self.queue.put(list(messages))

    def close(self):
        self.queue.put(None)
        self.thread.join()

    @staticmethod
    def play_audio_alert(voice, messages):

        from voice_demo.tts import (
            elevenlabs_is_configured,
            synthesize_elevenlabs_wav,
            synthesize_wav
        )

        use_elevenlabs = elevenlabs_is_configured()
        if voice is None and not use_elevenlabs:
            return False

        try:
            import winsound
        except ImportError as error:
            print("Could not initialize Windows audio playback:", error)
            return False

        for message in messages:
            audio_path = None
            try:
                with tempfile.NamedTemporaryFile(
                    suffix=".wav",
                    delete=False
                ) as audio_file:
                    audio_path = audio_file.name

                if use_elevenlabs:
                    try:
                        with open(audio_path, "wb") as audio_file:
                            synthesize_elevenlabs_wav(message, audio_file)
                    except Exception as error:
                        print(
                            "ElevenLabs alert voice failed; using local Piper:",
                            error
                        )
                        if voice is None:
                            from voice_demo.tts import load_voice

                            voice = load_voice()
                        with wave.open(audio_path, "wb") as wav_file:
                            synthesize_wav(voice, message, wav_file)
                else:
                    with wave.open(audio_path, "wb") as wav_file:
                        synthesize_wav(voice, message, wav_file)

                winsound.PlaySound(
                    audio_path,
                    winsound.SND_FILENAME
                )
                print("Spoken alert:", message)
            except Exception as error:
                print("Could not generate or play audio alert:", error)
                return False
            finally:
                if audio_path and os.path.exists(audio_path):
                    try:
                        os.remove(audio_path)
                    except OSError as error:
                        print("Could not remove temporary alert audio:", error)

        return True

    def _run(self):

        voice = None

        while True:
            messages = self.queue.get()
            if messages is None:
                return

            from voice_demo.tts import elevenlabs_is_configured

            if messages and voice is None and not elevenlabs_is_configured():
                try:
                    from voice_demo.tts import load_voice

                    voice = load_voice()
                except Exception as error:
                    print("Could not initialize Piper voice:", error)

            if messages and not self.play_audio_alert(voice, messages):
                voice = None
