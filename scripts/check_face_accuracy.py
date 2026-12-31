r"""Measure matching accuracy on a folder of photos. Nothing is uploaded or saved.

Use one folder per person who agreed to take part, each with at least 4 photos:
    data/faces/person-1/1.jpg, 2.jpg, 3.jpg, 4.jpg ...
The first 3 usable photos register the person and the rest test the matching.

Run from the project root:
    .\.venv\Scripts\python.exe -m scripts.check_face_accuracy data/faces
"""

import argparse
from pathlib import Path

import numpy as np

import face_engine
from face_engine import PHOTOS_PER_STUDENT, FaceEngine, PhotoError, find_match


PHOTO_TYPES = {".jpg", ".jpeg", ".png"}
Embeddings = dict[str, list[np.ndarray]]


def read_people(engine: FaceEngine, folder: Path) -> tuple[Embeddings, dict[str, int]]:
    people: Embeddings = {}
    rejected: dict[str, int] = {}
    for person in sorted(path for path in folder.iterdir() if path.is_dir()):
        embeddings = []
        for photo in sorted(person.iterdir()):
            if photo.suffix.lower() not in PHOTO_TYPES:
                continue
            try:
                embeddings.append(engine.embed_single_face(photo.read_bytes()))
            except PhotoError as error:
                rejected[str(error)] = rejected.get(str(error), 0) + 1
        if len(embeddings) > PHOTOS_PER_STUDENT:
            people[person.name] = embeddings
    return people, rejected


def measure(people: Embeddings) -> dict[str, int]:
    """Count results for registered people, and again as if each were a stranger."""
    templates = {name: items[:PHOTOS_PER_STUDENT] for name, items in people.items()}
    counts = {"tests": 0, "correct": 0, "missed": 0, "wrong": 0, "stranger_accepted": 0}
    for name, items in people.items():
        others = {key: value for key, value in templates.items() if key != name}
        for embedding in items[PHOTOS_PER_STUDENT:]:
            counts["tests"] += 1
            match, _ = find_match(embedding, templates)
            result = "missed" if match is None else "correct" if match == name else "wrong"
            counts[result] += 1
            counts["stranger_accepted"] += find_match(embedding, others)[0] is not None
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure face matching accuracy.")
    parser.add_argument("folder", type=Path, nargs="?", default=Path("data/faces"))
    folder = parser.parse_args().folder
    if not folder.is_dir():
        parser.error(f"Folder not found: {folder}")

    people, rejected = read_people(FaceEngine(), folder)
    for reason, count in rejected.items():
        print(f"Skipped {count}: {reason}")
    if len(people) < 2:
        parser.error(f"Need at least 2 people with {PHOTOS_PER_STUDENT + 1} usable photos each.")

    counts = measure(people)
    print(f"\nPeople: {len(people)}   Test photos: {counts['tests']}")
    print(f"Match threshold: {face_engine.MATCH_THRESHOLD}")
    for key, label in (
        ("correct", "Recognised correctly"),
        ("missed", "Not recognised"),
        ("wrong", "Recognised as someone else"),
        ("stranger_accepted", "Accepted when not registered"),
    ):
        print(f"{label:<30}{counts[key]:>6}  {100 * counts[key] / counts['tests']:.1f}%")


if __name__ == "__main__":
    main()