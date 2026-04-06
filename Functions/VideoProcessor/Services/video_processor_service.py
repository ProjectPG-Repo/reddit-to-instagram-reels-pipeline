import logging
import os
import shutil
import tempfile
import traceback
import uuid
from typing import Optional

import numpy as np
import pysrt
from PIL import Image, ImageDraw, ImageFont
from azure.functions import InputStream
from moviepy import VideoFileClip, ColorClip, ImageClip, CompositeVideoClip
from moviepy.video.fx.Resize import Resize
import emoji

from .blob_service import BlobService
from .openai_service import OpenAIService
from .subtitle_service import SubtitleService
from ..Models.video_processing_config import VideoProcessorConfig


class VideoProcessorService:
    def __init__(self, config: VideoProcessorConfig):
        self.config = config
        self.config.validate()

        self.temp_dir = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
        os.environ["IMAGEIO_TEMP"] = self.temp_dir
        os.environ["TMPDIR"] = self.temp_dir

        self.blob_service = BlobService(self.config.storage_connection_string)
        self.openai_service = OpenAIService(self.config)
        self.subtitle_service = SubtitleService(self.config)

    def run(self, blob: InputStream) -> None:
        inbound_client = None
        try:
            inbound_client = self.blob_service.get_container_client(self.config.inbound_container_name)
            outbound_client = self.blob_service.get_container_client(self.config.outbound_container_name)
            font_client = self.blob_service.get_container_client(self.config.font_container_name)
            logo_client = self.blob_service.get_container_client(self.config.logo_container_name)
            captions_client = self.blob_service.get_container_client(self.config.captions_container_name)
            srt_client = self.blob_service.get_container_client(self.config.srt_blob_container_name)

            input_blob_name = blob.name
            file_extension = os.path.splitext(input_blob_name)[1].lower()
            if file_extension not in self.config.supported_video_extensions:
                logging.info("Skipping unsupported video file type: %s", input_blob_name)
                return

            input_path_parts = input_blob_name.split('/')
            input_file_path = os.path.join(self.temp_dir, *input_path_parts)
            output_file_path = os.path.join(self.temp_dir, f'processed_{input_path_parts[-1]}')
            font_path = os.path.join(self.temp_dir, self.config.font_blob_name)
            emoji_font_path = os.path.join(self.temp_dir, self.config.emoji_font_blob_name)
            logo_path = os.path.join(self.temp_dir, self.config.logo_blob_name)

            os.makedirs(os.path.dirname(input_file_path), exist_ok=True)
            os.makedirs(os.path.dirname(output_file_path), exist_ok=True)
            os.makedirs(os.path.dirname(font_path), exist_ok=True)
            os.makedirs(os.path.dirname(emoji_font_path), exist_ok=True)
            os.makedirs(os.path.dirname(logo_path), exist_ok=True)

            if not self.blob_service.download_blob_from_input_stream(blob, input_file_path):
                logging.error("Blob download failed. Aborting processing.")
                return

            self.blob_service.download_blob(font_client, self.config.font_blob_name, font_path)
            self.blob_service.download_blob(font_client, self.config.emoji_font_blob_name, emoji_font_path)
            self.blob_service.download_blob(logo_client, self.config.logo_blob_name, logo_path)

            srt_blob_name = self.subtitle_service.get_srt_blob_name(input_blob_name)
            srt_path = os.path.join(self.temp_dir, srt_blob_name)

            if self.config.ai_generated_subtitles:
                logging.info("Generating subtitles for video: %s", input_blob_name)
                try:
                    self.subtitle_service.transcribe_video_to_srt(input_file_path, srt_path)
                    self.blob_service.upload_file(srt_client, srt_path, srt_blob_name)
                except Exception as exc:
                    logging.error("Failed to generate subtitles: %s", exc)
                    with open(srt_path, "w", encoding="utf-8") as srt_file:
                        srt_file.write("")
            else:
                try:
                    self.blob_service.download_blob(srt_client, srt_blob_name, srt_path)
                except Exception as exc:
                    logging.error("Error downloading SRT blob: %s. Creating an empty subtitles file.", exc)
                    with open(srt_path, "w", encoding="utf-8") as empty_file:
                        empty_file.write("")

            srt_contents = self.subtitle_service.read_srt_contents(srt_path)
            onscreen_title = os.path.splitext(input_blob_name.removeprefix('inbound/'))[0]

            generated_emojis = self.openai_service.generate_emojis(onscreen_title, srt_contents)
            generated_onscreen_caption = f"{onscreen_title} {generated_emojis}".strip()
            logging.info("Generated caption: %s", generated_onscreen_caption)

            generated_instagram_caption = self.openai_service.generate_caption(onscreen_title, srt_contents)

            processed_video_path = self.resize_and_overlay_video(
                input_file_path,
                output_file_path,
                srt_path,
                font_path,
                emoji_font_path,
                self.config.font_size,
                self.config.default_caption_color,
                logo_path,
                generated_onscreen_caption,
            )

            self.blob_service.upload_text(captions_client, f"{onscreen_title}.txt", generated_instagram_caption)

            if processed_video_path and os.path.exists(processed_video_path):
                with open(processed_video_path, 'rb') as output_file:
                    outbound_client.upload_blob(name=os.path.basename(blob.name), data=output_file, overwrite=True)
                logging.info("Successfully processed and uploaded: %s", processed_video_path)
            else:
                logging.error("Failed to process video: %s", input_blob_name)

        except Exception as exc:
            logging.error("Error during processing: %s", exc)
            logging.error(traceback.format_exc())
        finally:
            try:
                shutil.rmtree(self.temp_dir, ignore_errors=True)
            except Exception:
                pass

    def resize_and_overlay_video(
        self,
        input_video_path: str,
        output_video_path: str,
        srt_path: str,
        font_path: str,
        emoji_font_path: str,
        font_size: int,
        caption_color,
        logo_path: str,
        generated_caption: str = "",
        caption_font_size: Optional[int] = None,
    ) -> Optional[str]:
        if not os.path.exists(srt_path):
            logging.error("Subtitle file not found: %s", srt_path)
            return None

        def render_subtitle_image(text: str, video_size, font_path: str, emoji_font_path: str, initial_font_size: int, caption_color, is_caption: bool = False):
            if not (text or "").strip():
                height = 380 if is_caption else 120
                return np.array(Image.new("RGBA", (video_size[0], height), (0, 0, 0, 0)))

            max_width = video_size[0] - (self.config.caption_width_padding if is_caption else self.config.subtitle_width_padding)
            font_size_inner = initial_font_size
            emoji_scale_factor = self.config.emoji_scale_factor
            base_img_height = self.config.caption_base_image_height if is_caption else self.config.subtitle_base_image_height
            line_spacing = self.config.line_spacing
            emoji_chars = {char for char in text if char in emoji.EMOJI_DATA}

            dummy_img = Image.new("RGBA", (1, 1), (255, 255, 255, 0))
            dummy_draw = ImageDraw.Draw(dummy_img)

            def get_char_metrics(char, font):
                bbox = dummy_draw.textbbox((0, 0), char, font=font)
                width = bbox[2] - bbox[0]
                height = bbox[3] - bbox[1]
                ascent, descent = font.getmetrics()
                return width, height, ascent, descent

            while True:
                font = ImageFont.truetype(font_path, font_size_inner)
                emoji_font = ImageFont.truetype(emoji_font_path, int(font_size_inner * emoji_scale_factor))

                lines = []
                current_line = ""
                max_line_ascent = 0
                max_line_descent = 0

                for word in text.split():
                    test_line = f"{current_line} {word}".strip()
                    test_line_width = 0
                    line_ascent = 0
                    line_descent = 0

                    for char in test_line:
                        char_font = emoji_font if char in emoji_chars else font
                        width, _, ascent, descent = get_char_metrics(char, char_font)
                        test_line_width += width
                        line_ascent = max(line_ascent, ascent)
                        line_descent = max(line_descent, descent)

                    if test_line_width <= max_width:
                        current_line = test_line
                        max_line_ascent = line_ascent
                        max_line_descent = line_descent
                    else:
                        lines.append((current_line, max_line_ascent, max_line_descent))
                        current_line = word
                        max_line_ascent = 0
                        max_line_descent = 0
                        for char in word:
                            char_font = emoji_font if char in emoji_chars else font
                            _, _, ascent, descent = get_char_metrics(char, char_font)
                            max_line_ascent = max(max_line_ascent, ascent)
                            max_line_descent = max(max_line_descent, descent)

                if current_line:
                    lines.append((current_line, max_line_ascent, max_line_descent))

                total_text_height = sum(line_ascent + line_descent for _, line_ascent, line_descent in lines) + (len(lines) - 1) * line_spacing
                required_height = total_text_height + 40

                if required_height > base_img_height and font_size_inner > 12:
                    font_size_inner -= 2
                else:
                    break

            actual_img_height = max(base_img_height, int(required_height))
            img = Image.new("RGBA", (video_size[0], actual_img_height), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            y_offset = (actual_img_height - total_text_height) // 2

            for line_text, line_ascent, line_descent in lines:
                line_width = sum(
                    get_char_metrics(char, emoji_font if char in emoji_chars else font)[0]
                    for char in line_text
                )
                x_offset = (video_size[0] - line_width) // 2
                baseline_y = y_offset + line_ascent

                for char in line_text:
                    char_font = emoji_font if char in emoji_chars else font
                    char_width, _, char_ascent, _ = get_char_metrics(char, char_font)

                    if char in emoji_chars:
                        emoji_y_offset = int(font_size_inner * 0.1)
                        y_pos = baseline_y - char_ascent - emoji_y_offset
                        draw.text((int(x_offset), int(y_pos)), char, font=char_font, fill=caption_color, embedded_color=True)
                    else:
                        y_pos = baseline_y - char_ascent
                        draw.text((int(x_offset), int(y_pos)), char, font=char_font, fill=caption_color)

                    x_offset += char_width

                y_offset += line_ascent + line_descent + line_spacing

            return np.array(img)

        logging.info("Starting video resize and overlay: %s", input_video_path)
        try:
            with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False, dir=self.temp_dir) as temp_audio:
                temp_audio_path = temp_audio.name

            subtitles = pysrt.open(srt_path)

            with VideoFileClip(input_video_path) as video_metadata:
                original_width, original_height = video_metadata.size
                video_duration = video_metadata.duration

            logging.info("Original video dimensions: %s x %s", original_width, original_height)

            target_aspect = self.config.video_target_aspect_ratio
            if original_width / original_height > target_aspect:
                new_width = original_width
                new_height = int(new_width / target_aspect)
            else:
                new_height = original_height
                new_width = int(new_height * target_aspect)

            new_width = new_width if new_width % 2 == 0 else new_width + 1
            new_height = new_height if new_height % 2 == 0 else new_height + 1

            resized_width = min(original_width, new_width)
            resized_height = min(original_height, new_height)
            x_offset = (new_width - resized_width) // 2
            y_offset = (new_height - resized_height) // 2

            caption_font_size = caption_font_size or self.config.caption_font_size
            generated_caption = self.openai_service.remove_zero_width_emojis(generated_caption)
            generated_caption = generated_caption.replace('\uFE0F', '')
            caption_margin_from_top = int(y_offset * self.config.caption_margin_ratio)
            caption_y_position = caption_margin_from_top

            caption_clip = None
            if generated_caption.strip():
                caption_image = render_subtitle_image(
                    generated_caption,
                    (new_width, 400),
                    font_path,
                    emoji_font_path,
                    caption_font_size,
                    caption_color,
                    is_caption=True,
                )
                caption_clip = ImageClip(caption_image, duration=video_duration).with_position(("center", caption_y_position))

            subtitle_clips = []
            for sub in subtitles:
                start = (
                    sub.start.hours * 3600 +
                    sub.start.minutes * 60 +
                    sub.start.seconds +
                    sub.start.milliseconds / 1000.0
                )
                end = (
                    sub.end.hours * 3600 +
                    sub.end.minutes * 60 +
                    sub.end.seconds +
                    sub.end.milliseconds / 1000.0
                )

                if start >= video_duration or end > video_duration:
                    logging.warning("Skipping subtitle from %s to %s as it exceeds video duration %s", start, end, video_duration)
                    continue

                capitalized_text = (sub.text or "").upper().replace(".", "").strip()
                if not capitalized_text:
                    continue

                text_image = render_subtitle_image(
                    capitalized_text,
                    (new_width, 120),
                    font_path,
                    emoji_font_path,
                    font_size,
                    self.config.default_subtitle_color,
                )

                subtitle_y_position = y_offset + resized_height
                text_clip = (
                    ImageClip(text_image)
                    .with_start(start)
                    .with_end(end)
                    .with_position(("center", subtitle_y_position))
                )
                subtitle_clips.append(text_clip)

            overlay_image_clip = (
                ImageClip(logo_path, duration=video_duration)
                .resized(height=self.config.logo_height)
                .with_position(("right", "bottom"))
            )

            with VideoFileClip(input_video_path) as video:
                resize_effect = Resize(new_size=(resized_width, resized_height))
                resized_video = video.with_effects([resize_effect])
                background = ColorClip(size=(new_width, new_height), color=self.config.default_reel_background_color, duration=video_duration)

                clips = [
                    background,
                    resized_video.with_position((x_offset, y_offset)),
                    overlay_image_clip,
                    *subtitle_clips,
                ]
                if caption_clip is not None:
                    clips.insert(2, caption_clip)

                final_video = CompositeVideoClip(clips)
                final_video.audio = video.audio
                final_video = final_video.subclipped(0, video_duration)

                logging.info("Writing final video to: %s", output_video_path)
                final_video.write_videofile(
                    output_video_path,
                    remove_temp=True,
                    audio_codec=self.config.audio_codec,
                    audio=True,
                    threads=os.cpu_count() or 8,
                    preset=self.config.ffmpeg_preset,
                    bitrate=self.config.video_bitrate,
                    ffmpeg_params=["-pix_fmt", "yuv420p", "-b:a", self.config.audio_bitrate],
                    temp_audiofile=temp_audio_path,
                )

            logging.info("Video processing complete: %s", output_video_path)
            return output_video_path
        except Exception as exc:
            logging.error("Error processing video: %s", exc)
            logging.error(traceback.format_exc())
            return None
