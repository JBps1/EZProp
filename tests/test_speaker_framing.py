import unittest

import numpy as np

from speaker_framing import SAMPLE_FPS, Face, face_tracks, picture_band, speaker_cuts


class SpeakerFramingTest(unittest.TestCase):
    def test_cuts_between_speakers_despite_detection_order_and_a_brief_reaction(self):
        frames = 5 * SAMPLE_FPS
        observations = []
        for index in range(frames):
            left_speaks = index < 2 * SAMPLE_FPS
            left = Face(0.25, 0.42, 0.12, 0.10 * (index % 2) if left_speaks else 0)
            right = Face(0.75, 0.52, 0.12, 0.10 * (index % 2) if not left_speaks else 0)
            if index == 17:
                right = Face(right.x, right.y, right.height, 0.16)
            observations.append([right, left] if index % 2 else [left, right])
        cuts = speaker_cuts(face_tracks(observations), frames, np.ones(frames, dtype=bool))
        self.assertEqual([track for _, track in cuts], [0, 1])
        self.assertEqual(cuts[0][0], 0)
        self.assertLessEqual(abs(cuts[1][0] - 2 * SAMPLE_FPS), 5)

    def test_ignores_mouth_motion_during_silence(self):
        frames = SAMPLE_FPS * 2
        tracks = face_tracks([
            [Face(0.25, 0.42, 0.12, 0.15 * (index % 2)), Face(0.75, 0.52, 0.12, 0)]
            for index in range(frames)
        ])
        self.assertEqual(speaker_cuts(tracks, frames, np.zeros(frames, dtype=bool)), [])

    def test_uses_the_picture_band_instead_of_sparse_chat_above_it(self):
        rows = np.zeros((3, 100))
        rows[:, :15] = 0.15
        rows[:, 24:74] = 0.8
        self.assertEqual(picture_band(rows, 0.39, 0.52, 0.33), (0.24, 0.74))
