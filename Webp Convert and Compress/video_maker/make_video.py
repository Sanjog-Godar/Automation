#!/usr/bin/env python3
"""Turn 5 photos into a 14.8 s vertical edit (zooms, whips, motion blur, 3D tilt, music).

  python make_video.py photos/ -o out.mp4        # one video (photos used in filename order)
  python make_video.py --batch clients/ -o out/  # one video per sub-folder of 5 photos

Needs: pip install opencv-python numpy pillow   and ffmpeg on the PATH.
"""
import argparse, json, subprocess, sys
from pathlib import Path
import cv2, numpy as np
from PIL import Image, ImageOps

HERE = Path(__file__).resolve().parent
T = json.loads((HERE / "template.json").read_text())
W, H, FPS = T["width"], T["height"], T["fps"]
M = [np.array(m) for m in T["matrices"]]

SHUTTER = 0.7    # motion blur strength (0 = none)
SAMPLES = 32     # maximum blur quality
LIGHT = 0.20     # light-ray strength on photo 2
SHADOW = 0.55    # soft corner shadows on photo 5
TILT_FROM = 284  # from this frame photo 5 floats on black instead of mirroring

def load(path):
    """Read a photo, respect phone rotation, crop to fill 9:16."""
    im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
    im = ImageOps.fit(im, (W, H), Image.LANCZOS)
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)

def warp(img, i, seg):
    a, b = T["segments"][seg]
    prev, nxt = M[max(i - 1, a)], M[min(i + 1, b - 1)]
    vel = (nxt - prev) / (2 if a < i < b - 1 else 1)
    tilt = i >= TILT_FROM
    # how far do the corners travel in one frame? more travel = more blur samples
    c = np.float64([[[0, 0], [W, 0], [W, H], [0, H]]])
    travel = np.abs(cv2.perspectiveTransform(c, M[i] + vel * .5)
                    - cv2.perspectiveTransform(c, M[i] - vel * .5)).max() * SHUTTER
    n = int(np.clip(travel / 3, 1, SAMPLES))
    acc = np.zeros((H, W, 3), np.float32)
    if tilt:  # mirror left/right only, so black shows just above and below
        wide = np.array([[1, 0, -W], [0, 1, 0], [0, 0, 1]], np.float64)
        sheet = np.full((H, W * 3), 1, np.float32)
    for k in range(n):
        d = ((k + .5) / n - .5) * SHUTTER
        m = M[i] + vel * d
        f = cv2.warpPerspective(img, m, (W, H), flags=cv2.INTER_LINEAR,
                                borderMode=cv2.BORDER_REFLECT).astype(np.float32)
        if tilt:
            f *= cv2.warpPerspective(sheet, m @ wide, (W, H))[..., None]
        acc += f
    return acc / n

yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

def light_rays(frame, t):
    """Soft diagonal beams drifting across the picture (screen blend)."""
    p = (xx * .8 - yy * .45) + t * 260
    rays = sum(np.exp(-(((p - c) % 900 - 450) / s) ** 2) for c, s in ((0, 55), (260, 30), (520, 80)))
    rays *= np.clip(1.2 - yy / H, 0, 1) * np.clip(1.2 - xx / W, 0, 1) * LIGHT
    colour = np.float32([190, 230, 255])  # warm, BGR
    return frame + rays[..., None] * (255 - frame) * (colour / 255)

def shadows(frame, k):
    """Dark soft blobs near the top corners, fading in (k: 0..1)."""
    s = sum(np.exp(-((xx - cx) / 110) ** 2 - ((yy - 160) / 420) ** 2) for cx in (20, W - 40))
    return frame * (1 - np.clip(s, 0, 1)[..., None] * SHADOW * k)

def render(i, photos):
    seg = next((s for s, (a, b) in enumerate(T["segments"]) if a <= i < b), None)
    if seg is None:
        return np.zeros((H, W, 3), np.uint8)
    out = warp(photos[seg], i, seg)
    if seg == 1:
        out = light_rays(out, (i - 80) / FPS)
    if seg == 4 and i >= 290:
        out = shadows(out, min((i - 290) / 24, 1))
    if i >= 346:  # final flick: repeated strips above and below
        step = int(H * .48)
        for dy in (-step, step):
            copy = cv2.warpAffine(out, np.float32([[1, 0, 0], [0, 1, dy * 1.25]]), (W, H))
            out = np.where(out.max(axis=2, keepdims=True) < 2, copy, out)
    return np.clip(out, 0, 255).astype(np.uint8)

def make(folder, output, music, progress=None):
    """Render the video. progress is an optional callable(percent, message)."""
    def report(pct, msg):
        if progress:
            progress(pct, msg)
    files = sorted(p for p in Path(folder).iterdir()
                   if p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"})
    if len(files) != 5:
        raise ValueError(f"Need exactly 5 photos, found {len(files)}")
    report(1, "Reading photos...")
    photos = [load(f) for f in files]
    total = T["total_frames"]
    music = Path(music) if music else None
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "bgr24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-"]
    if music and music.exists():
        cmd += ["-i", str(music), "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p",
            "-t", str(total / FPS), "-movflags", "+faststart", str(output)]
    try:
        ff = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    except FileNotFoundError:
        raise RuntimeError("FFmpeg was not found. Install FFmpeg and add it to the PATH.")
    for i in range(total):
        ff.stdin.write(render(i, photos).tobytes())
        if i % 5 == 0:
            report(2 + int(96 * i / total), f"Making video... {int(100 * i / total)}%")
    ff.stdin.close()
    if ff.wait():
        raise RuntimeError("FFmpeg failed to make the video.")
    report(100, "Done")
    print("saved", output)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", help="folder with 5 photos (or parent folder with --batch)")
    ap.add_argument("-o", "--output", default="out.mp4")
    ap.add_argument("--batch", action="store_true")
    ap.add_argument("--music", type=Path, default=HERE / "music.m4a")
    a = ap.parse_args()
    try:
        if a.batch:
            Path(a.output).mkdir(parents=True, exist_ok=True)
            for d in sorted(p for p in Path(a.folder).iterdir() if p.is_dir()):
                make(d, Path(a.output) / f"{d.name}.mp4", a.music)
        else:
            make(a.folder, a.output, a.music)
    except (ValueError, RuntimeError) as e:
        sys.exit(str(e))
