PHOTO TO VIDEO MAKER
====================

Easy way (no typing):
1. Install Python 3 (3.9 or newer, for example 3.11) and FFmpeg.
   FFmpeg: https://www.gyan.dev/ffmpeg/builds/ (add it to PATH).
2. Double-click "Start Video Maker.bat".
   The first time, it installs opencv-python, numpy and pillow for you.
3. Your browser opens a page. Pick 5 photos in the order you want,
   then press "Make My Video".
4. Watch the preview and press "Download video".

Keep the black window open while you use the page.
Close the window when you are done.

Notes:
- Photos can be JPG, PNG, WEBP or BMP. They are cropped to 9:16 (phone shape).
- Vertical photos with the person near the middle look best.
- The built-in music is used by default. You can pick your own song on the page,
  or turn the music off.
- The app runs only on your computer. Photos are not uploaded to the internet.

Manual / batch use (old way):
  python make_video.py photos -o out.mp4
  python make_video.py --batch clients -o results

Needs: pip install opencv-python numpy pillow   and ffmpeg on the PATH.
