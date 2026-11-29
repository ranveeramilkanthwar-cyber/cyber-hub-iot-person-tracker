import math
import os
import sys
import numpy as np

_DIR = os.path.dirname(os.path.abspath(__file__))
if _DIR not in sys.path:
    sys.path.insert(0, _DIR)

from mp_palmdet import MPPalmDet
from mp_handpose import MPHandPose


def _dist(p1, p2) -> float:
    return math.hypot(float(p1[0]) - float(p2[0]), float(p1[1]) - float(p2[1]))


def _joint_angle_deg(a, b, c) -> float:
    """Returns bend angle (0 deg = straight, 90+ deg = bent) between vectors a->b and b->c."""
    v1x, v1y = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
    v2x, v2y = float(c[0]) - float(b[0]), float(c[1]) - float(b[1])
    n1 = math.hypot(v1x, v1y)
    n2 = math.hypot(v2x, v2y)
    if n1 < 1e-4 or n2 < 1e-4:
        return 180.0
    cos_a = max(-1.0, min(1.0, (v1x * v2x + v1y * v2y) / (n1 * n2)))
    return math.degrees(math.acos(cos_a))


def count_extended_fingers(lm21: np.ndarray) -> int:
    """
    Counts extended fingers (0..5) from 21 hand landmarks [(x, y), ...].
    Uses scale-normalized distances from wrist + joint straightness so it works
    for left/right hands and arbitrary hand orientation.
    """
    wrist = lm21[0]
    palm_size = _dist(wrist, lm21[9])
    if palm_size < 18.0:
        return 0

    count = 0

    # Four main fingers: Index(5,6,8), Middle(9,10,12), Ring(13,14,16), Pinky(17,18,20)
    for mcp, pip, tip in ((5, 6, 8), (9, 10, 12), (13, 14, 16), (17, 18, 20)):
        tip_far = _dist(wrist, lm21[tip]) > _dist(wrist, lm21[pip]) * 1.10
        tip_above_mcp = _dist(wrist, lm21[tip]) > _dist(wrist, lm21[mcp]) * 1.28
        straight = _joint_angle_deg(lm21[mcp], lm21[pip], lm21[tip]) < 62.0
        if tip_far and tip_above_mcp and straight:
            count += 1

    # Thumb: compare tip (4) vs MCP (2) distance to pinky base (17) & index base (5)
    thumb_out = _dist(lm21[4], lm21[17]) > _dist(lm21[2], lm21[17]) * 1.24
    thumb_apart = _dist(lm21[4], lm21[5]) > palm_size * 0.44
    thumb_straight = _joint_angle_deg(lm21[1], lm21[2], lm21[4]) < 48.0
    if thumb_out and thumb_apart and thumb_straight:
        count += 1

    return count


class FingerGestureDetector:
    """100% offline OpenCV DNN palm + 21-landmark hand gesture finger counter."""

    GESTURE_MAP = {
        1: ("1_FINGER",  "LED6:FADE",    3.4, "1 Finger [Pin 6]: Fade In/Out"),
        2: ("2_FINGERS", "LED6:BLINK6",  6.0, "2 Fingers [Pin 5+6]: Blink 6s"),
        3: ("3_FINGERS", "LED6:ON1",     1.0, "3 Fingers [Pin 6]: On 1s"),
        4: ("4_FINGERS", "LED6:BLINK10", 10.0, "4 Fingers [Pin 5+6]: Blink Pattern 10s"),
        5: ("PALM",      "LED6:ON5",     5.0, "Palm [Pin 6]: On 5s"),
    }

    def __init__(self, palm_score=0.55, pose_conf=0.55):
        palm_onnx = os.path.join(_DIR, "palm_detection_mediapipe_2023feb.onnx")
        pose_onnx = os.path.join(_DIR, "handpose_estimation_mediapipe_2023feb.onnx")
        if not (os.path.exists(palm_onnx) and os.path.exists(pose_onnx)):
            raise FileNotFoundError("Missing MediaPipe ONNX models in hand_gesture/")
        self.palm_detector = MPPalmDet(
            modelPath=palm_onnx,
            nmsThreshold=0.3,
            scoreThreshold=palm_score,
        )
        self.pose_detector = MPHandPose(
            modelPath=pose_onnx,
            confThreshold=pose_conf,
        )

    def detect(self, frame_bgr):
        """
        Detects clearest hand in frame and returns (finger_count, label)
        where finger_count is in 0..5, or (None, 'NONE') if no hand seen.
        """
        palms = self.palm_detector.infer(frame_bgr)
        if palms is None or len(palms) == 0:
            return None, "NONE"

        # Pick largest palm detection
        best_palm = max(
            palms,
            key=lambda p: max(0.0, (p[2] - p[0])) * max(0.0, (p[3] - p[1])),
        )
        try:
            handpose = self.pose_detector.infer(frame_bgr, best_palm)
        except Exception:
            return None, "NONE"

        if handpose is None:
            return None, "NONE"

        lm21 = handpose[4:67].reshape(21, 3)[:, :2]
        fingers = count_extended_fingers(lm21)
        if fingers in self.GESTURE_MAP:
            return fingers, self.GESTURE_MAP[fingers][0]
        return fingers, "FIST" if fingers == 0 else "UNKNOWN"
