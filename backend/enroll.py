import numpy as np

from face_engine.arcface_engine import FaceEngine
from database.mongodb import (
    create_user,
    get_user_by_username
)


class EnrollmentProcessor:

    POSITIONS = [
        "center",
        "left",
        "right",
        "up",
        "down"
    ]

    MIN_IMAGES_PER_POSITION = 5

    def __init__(self):

        self.engine = FaceEngine()

    def process_image(self, image):

        if image is None:
            return None, "Invalid image."

        embedding, face = (
            self.engine.get_face_embedding(image)
        )

        if embedding is None or face is None:

            return None, (
                "Exactly one clear face "
                "must be visible."
            )

        embedding = np.asarray(
            embedding,
            dtype=np.float32
        ).reshape(-1)

        # Normalize again for safety
        norm = np.linalg.norm(
            embedding
        )

        if norm <= 0:
            return None, (
                "Invalid face embedding."
            )

        embedding = (
            embedding / norm
        )

        return (
            embedding.tolist(),
            None
        )

    def create_embeddings(
        self,
        images_by_position
    ):

        embeddings = {}

        for position in self.POSITIONS:

            images = images_by_position.get(
                position,
                []
            )

            if len(images) < self.MIN_IMAGES_PER_POSITION:

                return None, (
                    f"{position}: at least "
                    f"{self.MIN_IMAGES_PER_POSITION} "
                    f"images are required."
                )

            position_embeddings = []

            for index, image in enumerate(images):

                embedding, error = (
                    self.process_image(image)
                )

                if error:

                    print(
                        f"{position} "
                        f"image {index + 1}: "
                        f"{error}"
                    )

                    continue

                # Validate ArcFace vector
                if len(embedding) != 512:

                    print(
                        f"{position} "
                        f"image {index + 1}: "
                        f"invalid embedding size"
                    )

                    continue

                position_embeddings.append(
                    embedding
                )

            if len(position_embeddings) < 3:

                return None, (
                    f"{position}: not enough "
                    f"valid face embeddings."
                )

            embeddings[position] = (
                position_embeddings
            )

            print(
                f"{position}: "
                f"{len(position_embeddings)} "
                f"valid embeddings"
            )

        return embeddings, None

    def register_user(
        self,
        username,
        department,
        user_type,
        year,
        images_by_position
    ):

        # ----------------------------------------------------
        # Duplicate check
        # ----------------------------------------------------

        existing_user = (
            get_user_by_username(
                username
            )
        )

        if existing_user:

            return False, (
                "Username already registered."
            )

        # ----------------------------------------------------
        # Generate embeddings
        # ----------------------------------------------------

        embeddings, error = (
            self.create_embeddings(
                images_by_position
            )
        )

        if error:

            return False, error

        # ----------------------------------------------------
        # Save to MongoDB
        # ----------------------------------------------------

        try:

            mongo_id = create_user(
                username=username,
                department=department,
                user_type=user_type,
                year=year,
                embeddings=embeddings
            )

            return True, str(
                mongo_id
            )

        except Exception as e:

            return False, (
                f"MongoDB save failed: {e}"
            )