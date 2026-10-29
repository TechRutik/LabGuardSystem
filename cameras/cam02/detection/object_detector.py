from pathlib import Path
import os

import torch
from ultralytics import YOLO


SNACK_DETECTION_INTERVAL = 8
SNACK_IMGSZ = 416
SNACK_CONFIDENCE = 0.55


class ObjectDetector:

    def __init__(
        self,
        model_path="models/yolo11n.pt",
        custom_model_path="models/snack_model.pt",
        confidence=0.25
    ):

        # Avoid letting CPU inference occupy every core and stall frame display.
        torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 2)))

        print("Loading general YOLO model...")

        self.model = YOLO(self.resolve_model_path(model_path))
        print("Loading custom snack YOLO model...")
        self.custom_model = YOLO(
            self.resolve_model_path(custom_model_path)
        )

        self.confidence = confidence

        print("Both YOLO models loaded successfully.")

    @staticmethod
    def resolve_model_path(model_path):

        path = Path(model_path)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent.parent / path

        return str(path)

    def detect_objects(self, frame):

        return self.detect_with_model(self.model, frame)

    def detect_custom_objects(self, frame):

        return self.detect_with_model(
            self.custom_model,
            frame,
            imgsz=SNACK_IMGSZ,
            confidence=SNACK_CONFIDENCE
        )

    def detect_with_model(self, model, frame, imgsz=640, confidence=None):

        results = model.predict(
            source=frame,
            conf=self.confidence if confidence is None else confidence,
            imgsz=imgsz,
            verbose=False,
            device="cpu"
        )

        return self.get_detections(results[0])

    @staticmethod
    def get_detections(result):

        detections = []

        if result.boxes is None:
            return detections

        names = result.names

        for box in result.boxes:

            x1, y1, x2, y2 = box.xyxy[0].tolist()

            confidence = float(box.conf[0])

            class_id = int(box.cls[0])

            class_name = names[class_id]

            detections.append({
                "class_id": class_id,
                "class_name": class_name,
                "confidence": confidence,
                "x1": int(x1),
                "y1": int(y1),
                "x2": int(x2),
                "y2": int(y2)
            })

        return detections
