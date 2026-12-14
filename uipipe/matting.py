"""Exact alpha from two renders of the same asset sheet: one on white, one on black (Gemini cannot output
transparency, but it can repaint the background of its own image). For every pixel
    on_white = a*F + (1-a)*255,  on_black = a*F   ->   a = 1 - (on_white - on_black)/255,  F = on_black / a
Glows, soft shadows and anti-aliased edges come out with their true transparency. The two images are aligned
first (the edit may shift the picture by a few pixels)."""
import cv2
import numpy as np


def _edges(img):
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    e = cv2.Canny(g, 40, 120).astype(np.float32)
    return cv2.GaussianBlur(e, (0, 0), 2)


def align(white, black):
    """Translate `black` onto `white` (phase correlation on edge maps; backgrounds differ, edges do not)."""
    if black.shape != white.shape:
        black = cv2.resize(black, (white.shape[1], white.shape[0]), interpolation=cv2.INTER_AREA)
    ew, eb = _edges(white), _edges(black)
    (dx, dy), resp = cv2.phaseCorrelate(ew, eb)
    M = np.float32([[1, 0, -dx], [0, 1, -dy]])
    try:  # sub-pixel refinement (ECC on the edge maps, translation only)
        _, M2 = cv2.findTransformECC(ew, eb, np.float32([[1, 0, dx], [0, 1, dy]]), cv2.MOTION_TRANSLATION,
                                     (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-5), None, 5)
        dx, dy = float(M2[0, 2]), float(M2[1, 2])
        M = np.float32([[1, 0, -dx], [0, 1, -dy]])
    except cv2.error:
        pass
    out = cv2.warpAffine(black, M, (white.shape[1], white.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return out, (round(float(dx), 2), round(float(dy), 2), round(float(resp), 3))


def matte(white, black, bg_white=None, bg_black=None):
    """-> BGRA uint8. bg_* default to the measured corner colours (Gemini's white is rarely exactly 255)."""
    black, shift = align(white, black)
    W = white.astype(np.float32)
    B = black.astype(np.float32)

    def corner(img):
        c = np.vstack([img[:8, :8].reshape(-1, 3), img[:8, -8:].reshape(-1, 3), img[-8:, :8].reshape(-1, 3), img[-8:, -8:].reshape(-1, 3)])
        return np.median(c, axis=0)
    bw = np.array(bg_white, np.float32) if bg_white is not None else corner(W)
    bb = np.array(bg_black, np.float32) if bg_black is not None else corner(B)
    # generalised: on_white = a*F + (1-a)*bw ; on_black = a*F + (1-a)*bb  ->  W - B = (1-a)(bw - bb)
    a = 1 - np.median((W - B) / np.maximum(bw - bb, 1), axis=2)
    a = np.clip(a, 0, 1)
    F = (B - (1 - a)[:, :, None] * bb) / np.maximum(a[:, :, None], 1e-3)
    F = np.clip(F, 0, 255)
    a = np.where(a < 0.02, 0, a)
    return np.dstack([F.astype(np.uint8), (a * 255).astype(np.uint8)]), shift
