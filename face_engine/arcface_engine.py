import cv2
import numpy as np

from uniface.detection import SCRFD
from uniface.recognition import ArcFace
from uniface.constants import SCRFDWeights


class FaceEngine:
    """
    Shared UniFace engine.

    Used by:
    1. Enrollment
    2. Detection

    Both must use this same engine so that the
    generated embeddings are compatible.
    """

    def __init__(self, detection_confidence=0.35):
        self.detection_confidence = detection_confidence

        print("Loading SCRFD face detector...")

        self.detector = SCRFD(
            model_name=SCRFDWeights.SCRFD_500M_KPS,
            confidence_threshold=detection_confidence,
            input_size=(640, 640)
        )

        print("Loading ArcFace...")

        self.recognizer = ArcFace()

        print("Face engine loaded successfully.")

    @staticmethod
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

    def detect_faces(self, frame):
        """
        Detect faces in an OpenCV BGR frame.
        """
        return self.detector.detect(frame)

    def get_embedding(self, frame, face):
        """
        Generate the normalized ArcFace embedding
        using the detected face landmarks.
        """

        if face is None:
            return None

        try:
            embedding = self.recognizer.get_normalized_embedding(
                frame,
                face.landmarks
            )

            return self.normalize_embedding(embedding)

        except Exception as e:
            print(f"Embedding error: {e}")
            return None

    def get_face_embedding(self, frame):
        """
        Convenience function.

        Used during enrollment when we expect
        exactly one face in the frame.

        Returns:
            embedding, face
        """

        faces = self.detect_faces(frame)

        if faces is None or len(faces) != 1:
            return None, None

        face = faces[0]

        embedding = self.get_embedding(
            frame,
            face
        )

        return embedding, face