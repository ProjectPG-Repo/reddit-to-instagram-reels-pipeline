import logging
import os
import glob
import uuid
from moviepy import VideoFileClip

from yt_dlp import YoutubeDL


class VideoDownloadService:
    def __init__(self, temp_dir: str):
        self.temp_dir = temp_dir

    def download_and_process_video(self, url: str, output_path: str) -> None:
        """
        Download video from URL and process it (resize to 720p).

        Args:
            url: Video URL to download
            output_path: Path where to save the processed video
        """
        base = os.path.join(self.temp_dir, f"dl_{uuid.uuid4().hex}")
        ydl_opts = {
            "format": "best",
            "outtmpl": base + ".%(ext)s",
            "http_headers": {"User-Agent": "Mozilla/5.0"},
        }

        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        candidates = glob.glob(base + ".*")
        if not candidates:
            raise RuntimeError("yt-dlp produced no output file")

        downloaded_path = candidates[0]
        logging.info("Downloaded file: %s (%d bytes)", downloaded_path, os.path.getsize(downloaded_path))

        # IMPORTANT: force MoviePy temp audio into a writable folder
        temp_audio = os.path.join(self.temp_dir, f"temp_audio_{uuid.uuid4().hex}.m4a")

        clip = None
        resized = None
        try:
            clip = VideoFileClip(downloaded_path)
            resized = clip.resized((1280, 720))
            resized.write_videofile(
                output_path,
                codec="libx264",
                audio_codec="aac",
                preset="veryfast",
                bitrate="2000k",
                audio_bitrate="96k",
                audio_fps=48000,
                fps=60,
                temp_audiofile=temp_audio,
                ffmpeg_params=["-pix_fmt", "yuv420p", "-b:a", "96k"],
            )
        finally:
            if resized:
                resized.close()
            if clip:
                clip.close()

        # Cleanup
        if os.path.exists(downloaded_path):
            os.remove(downloaded_path)
        if os.path.exists(temp_audio):
            os.remove(temp_audio)