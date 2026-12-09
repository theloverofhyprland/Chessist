import unittest

import cv2
import numpy as np
from PIL import Image

from fallback_cv import find_board


class FallbackCvTests(unittest.TestCase):
    def test_finds_perspective_checkerboard(self):
        board = np.zeros((640, 640, 3), dtype=np.uint8)
        colours = ((225, 210, 180), (85, 115, 145))
        for row in range(8):
            for column in range(8):
                cv2.rectangle(
                    board,
                    (column * 80, row * 80),
                    ((column + 1) * 80, (row + 1) * 80),
                    colours[(row + column) % 2],
                    -1,
                )

        canvas = np.full((900, 1200, 3), 35, dtype=np.uint8)
        source = np.float32([[0, 0], [639, 0], [639, 639], [0, 639]])
        target = np.float32([[245, 145], [960, 205], [880, 790], [180, 720]])
        transform = cv2.getPerspectiveTransform(source, target)
        rendered = cv2.warpPerspective(board, transform, (1200, 900))
        mask = cv2.warpPerspective(np.full((640, 640), 255, np.uint8), transform, (1200, 900))
        canvas[mask > 0] = rendered[mask > 0]

        candidate = find_board(Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB)))
        self.assertIsNotNone(candidate)
        self.assertGreaterEqual(candidate.score, 0.38)

    def test_rejects_blank_frame(self):
        image = Image.new("RGB", (1280, 720), (30, 30, 30))
        self.assertIsNone(find_board(image))


if __name__ == "__main__":
    unittest.main()
