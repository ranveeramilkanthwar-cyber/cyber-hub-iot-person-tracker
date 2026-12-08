import math
import os
import sys
import cv2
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

    # Four main fingers: Index(5,6,8), Middle(9,10,12), Ring(13,14,16), Pinky(17,18,20)
    main_count = 0
    for mcp, pip, tip in ((5, 6, 8), (9, 10, 12), (13, 14, 16), (17, 18, 20)):
        tip_far = _dist(wrist, lm21[tip]) > _dist(wrist, lm21[pip]) * 1.08
        tip_above_mcp = _dist(wrist, lm21[tip]) > _dist(wrist, lm21[mcp]) * 1.24
        straight = _joint_angle_deg(lm21[mcp], lm21[pip], lm21[tip]) < 65.0
        if tip_far and tip_above_mcp and straight:
            main_count += 1

    # Thumb check: distinguish tucked-thumb (4 fingers) from open-palm (5) without
    # false-triggering on a casually relaxed thumb during 1/2/3 finger signs.
    t_out = _dist(lm21[4], lm21[17]) / max(1e-4, _dist(lm21[2], lm21[17]))
    t_apt = _dist(lm21[4], lm21[5]) / palm_size
    t_pal = _dist(lm21[4], lm21[9]) / palm_size
    t_ang = _joint_angle_deg(lm21[1], lm21[2], lm21[4])

    if main_count == 4:
        # Open palm (even vertical flat stop palm) vs 4-fingers (thumb tucked across palm)
        thumb_open = (t_out >= 0.84) and (t_apt >= 0.20) and (t_pal >= 0.37) and (t_ang < 48.0)
    else:
        # Strict check when 0..3 main fingers are up so a relaxed thumb isn't miscounted
        thumb_open = (
            (t_out > 1.32)
            and (t_apt > 0.52)
            and (t_pal > 0.70)
            and (t_ang < 32.0)
            and (_dist(wrist, lm21[4]) > _dist(wrist, lm21[2]) * 1.15)
        )

    return main_count + (1 if thumb_open else 0)


class FingerGestureDetector:
    """100% offline OpenCV DNN palm + 21-landmark hand gesture finger counter."""

    GESTURE_MAP = {
        1: ("1_FINGER",  "CAM_NUM:1", 3.4, "1 Finger [Odd -> LED1 Pin5]: Fade In/Out"),
        2: ("2_FINGERS", "CAM_NUM:2", 6.0, "2 Fingers [Even -> Pin5+6]: Blink 6s"),
        3: ("3_FINGERS", "CAM_NUM:3", 1.0, "3 Fingers [Odd -> LED1 Pin5]: On 1s"),
        4: ("4_FINGERS", "CAM_NUM:4", 6.0,  "4 Fingers [Even -> Pin5+6]: Blink Pattern 6s"),
        5: ("PALM",      "CAM_NUM:5", 5.0, "Palm [Odd -> LED1 Pin5]: On 5s"),
    }

    def __init__(self, palm_score=0.36, pose_conf=0.36):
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

    @staticmethod
    def _shift_palms(palms, offset_x: int, offset_y: int):
        """Translates palm bbox and 7 keypoints from crop coords into full-frame coords."""
        mapped = np.array(palms, dtype=np.float32, copy=True)
        mapped[:, 0] += offset_x
        mapped[:, 1] += offset_y
        mapped[:, 2] += offset_x
        mapped[:, 3] += offset_y
        for k in range(4, 18, 2):
            mapped[:, k] += offset_x
            mapped[:, k + 1] += offset_y
        return mapped

    def detect(self, frame_bgr, rois=None):
        """
        Detects clearest hand in frame and returns (finger_count, label)
        where finger_count is in 0..5, or (None, 'NONE') if no hand seen.
        Tries full frame first, then person/center zoom ROIs for room distance,
        then border-padded frame for close-up hands near lens/edges.
        """
        h, w = frame_bgr.shape[:2]
        img_for_infer = frame_bgr
        palms = self.palm_detector.infer(frame_bgr)

        # Pass 2: Zoomed person/center ROI for seated/standing desk distance (0.8m-2.5m)
        if (palms is None or len(palms) == 0) and min(h, w) >= 240:
            search_rois = []
            if rois:
                for (rx1, ry1, rx2, ry2) in rois[:2]:
                    rw = rx2 - rx1
                    rh = ry2 - ry1
                    cx = (rx1 + rx2) * 0.5
                    cy = ry1 + rh * 0.45
                    side = max(180.0, min(float(max(h, w)), max(rw, rh * 0.75) * 1.15))
                    sx1 = max(0, int(cx - side * 0.5))
                    sy1 = max(0, int(cy - side * 0.5))
                    sx2 = min(w, int(sx1 + side))
                    sy2 = min(h, int(sy1 + side))
                    if (sx2 - sx1) >= 120 and (sy2 - sy1) >= 120:
                        search_rois.append((sx1, sy1, sx2, sy2))
            else:
                # Center 60% crop gives BlazePalm ~1.7x zoom on seated subjects
                search_rois.append((int(w * 0.18), int(h * 0.10), int(w * 0.82), int(h * 0.90)))

            for sx1, sy1, sx2, sy2 in search_rois:
                sub_palms = self.palm_detector.infer(frame_bgr[sy1:sy2, sx1:sx2])
                if sub_palms is not None and len(sub_palms) > 0:
                    palms = self._shift_palms(sub_palms, sx1, sy1)
                    img_for_infer = frame_bgr
                    break

        # Pass 3: Border-padded frame for ultra-close-up hands clipping edges
        if palms is None or len(palms) == 0:
            pad_y, pad_x = max(40, h // 4), max(40, w // 4)
            img_for_infer = cv2.copyMakeBorder(
                frame_bgr, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_CONSTANT, value=(0, 0, 0)
            )
            palms = self.palm_detector.infer(img_for_infer)
            if palms is None or len(palms) == 0:
                return None, "NONE"

        # Pick largest palm detection
        best_palm = max(
            palms,
            key=lambda p: max(0.0, (p[2] - p[0])) * max(0.0, (p[3] - p[1])),
        )
        try:
            handpose = self.pose_detector.infer(img_for_infer, best_palm)
        except Exception:
            return None, "NONE"

        if handpose is None:
            return None, "NONE"

        lm21 = handpose[4:67].reshape(21, 3)[:, :2]
        fingers = count_extended_fingers(lm21)
        if fingers in self.GESTURE_MAP:
            return fingers, self.GESTURE_MAP[fingers][0]
        return fingers, "FIST" if fingers == 0 else "UNKNOWN"
