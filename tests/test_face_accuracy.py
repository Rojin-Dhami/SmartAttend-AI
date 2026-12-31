import unittest

import numpy as np

from face_engine import EMBEDDING_SIZE
from scripts.check_face_accuracy import measure


def face(index):
    vector = np.zeros(EMBEDDING_SIZE, dtype=np.float32)
    vector[index] = 1
    return vector


class AccuracyTests(unittest.TestCase):
    def test_each_kind_of_result_is_counted(self):
        people = {
            "a": [face(0)] * 3 + [face(0), face(1), face(9)],
            "b": [face(1)] * 3 + [face(1)],
        }
        self.assertEqual(
            measure(people),
            {"tests": 4, "correct": 2, "missed": 1, "wrong": 1, "stranger_accepted": 1},
        )


if __name__ == "__main__":
    unittest.main()