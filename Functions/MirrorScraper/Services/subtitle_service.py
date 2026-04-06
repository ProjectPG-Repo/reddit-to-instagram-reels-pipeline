import logging
import os
import re

from yt_dlp import YoutubeDL


class SubtitleService:
    def __init__(self, language: str = 'en'):
        self.language = language

    def download_and_convert_subtitles(self, url: str, base_path: str) -> str | None:
        """
        Downloads subtitles as VTT and converts to SRT.

        Args:
            url: Video URL
            base_path: Base path for subtitle files (without extension)

        Returns:
            Path to SRT file if successful, None otherwise
        """
        try:
            logging.info(f"Starting subtitle download from URL: {url}")

            ydl_opts = {
                "skip_download": True,
                "outtmpl": base_path + ".%(ext)s",
                # Subtitles
                "writesubtitles": True,
                "writeautomaticsub": True,
                "subtitleslangs": [self.language],
                "subtitlesformat": "vtt",
                "quiet": True,
            }

            with YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])

            # Force exact expected filename
            vtt_path = f"{base_path}.{self.language}.vtt"

            if not os.path.exists(vtt_path):
                logging.info(f"No {self.language} VTT subtitles found.")
                return None

            # Convert to SRT
            with open(vtt_path, "r", encoding="utf-8", errors="ignore") as f:
                vtt_text = f.read()

            srt_text = self._vtt_to_srt(vtt_text)
            srt_path = f"{base_path}.{self.language}.srt"

            with open(srt_path, "w", encoding="utf-8") as f:
                f.write(srt_text)

            logging.info(f"Subtitles converted: {vtt_path} -> {srt_path}")
            return srt_path

        except Exception as e:
            logging.error(f"SRT generation failed: {str(e)}", exc_info=True)
            return None

    def _vtt_to_srt(self, vtt_text: str) -> str:
        """Convert VTT subtitle format to SRT format."""
        vtt_text = vtt_text.replace("\r\n", "\n").replace("\r", "\n")
        lines = vtt_text.split("\n")

        out = []
        cue_index = 1
        cue_lines = []
        in_cue = False

        def flush():
            nonlocal cue_index, cue_lines
            if cue_lines:
                out.append(str(cue_index))
                out.extend(cue_lines)
                out.append("")
                cue_index += 1
                cue_lines = []

        for line in lines:
            s = line.strip()

            # Skip header and notes
            if s == "WEBVTT" or s.startswith("NOTE"):
                continue

            if re.match(r"^\d\d:\d\d:\d\d\.\d\d\d\s-->\s\d\d:\d\d:\d\d\.\d\d\d", s):
                flush()
                in_cue = True
                cue_lines.append(s.replace(".", ","))
                continue

            if in_cue:
                if s == "":
                    flush()
                    in_cue = False
                else:
                    cue_lines.append(line)

        flush()
        return "\n".join(out).strip() + "\n"