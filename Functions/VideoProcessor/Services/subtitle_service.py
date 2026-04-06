import logging
import os
import re
import time
from datetime import timedelta
from moviepy.editor import VideoFileClip
from azure.cognitiveservices.speech import AudioConfig, ResultReason, SpeechConfig, SpeechRecognizer


class SubtitleService:
    def __init__(self, config):
        self.config = config

    @staticmethod
    def format_timestamp(seconds: float) -> str:
        td = timedelta(seconds=seconds)
        total_seconds = int(td.total_seconds())
        milliseconds = int((td.total_seconds() - total_seconds) * 1000)
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

    @staticmethod
    def split_text_by_punctuation(text: str, start_time: float, end_time: float):
        segments = re.split(r'(?<=[.!?,])\s+', text)
        total_duration = end_time - start_time
        total_chars = sum(len(segment) for segment in segments)
        result = []
        current_start_time = start_time

        for segment in segments:
            proportion = len(segment) / total_chars if total_chars > 0 else 1 / max(len(segments), 1)
            duration = total_duration * proportion
            current_end_time = current_start_time + duration
            result.append((segment.strip(), current_start_time, current_end_time))
            current_start_time = current_end_time
        return result

    def transcribe_video_to_srt(self, video_path: str, output_srt_path: str) -> None:
        subtitles = []
        logging.info("Starting transcription for: %s", video_path)

        try:
            audio_path = os.path.join(os.path.dirname(output_srt_path), "audio.wav")
            with VideoFileClip(video_path) as video:
                video.audio.write_audiofile(audio_path, codec='pcm_s16le')
                duration = video.duration

            speech_config = SpeechConfig(subscription=self.config.speech_key, region=self.config.speech_service_region)
            audio_config = AudioConfig(filename=audio_path)
            recognizer = SpeechRecognizer(speech_config=speech_config, audio_config=audio_config)

            def recognition_cb(evt):
                if evt.result.reason == ResultReason.RecognizedSpeech:
                    start_time = evt.result.offset / 10_000_000
                    duration = evt.result.duration / 10_000_000
                    end_time = start_time + duration
                    new_segments = self.split_text_by_punctuation(evt.result.text, start_time, end_time)
                    subtitles.extend(new_segments)
                    logging.debug("Recognized text: %s", evt.result.text)

            recognizer.recognized.connect(recognition_cb)
            recognizer.start_continuous_recognition()
            time.sleep(duration + 2)
            recognizer.stop_continuous_recognition()

            if subtitles:
                with open(output_srt_path, "w", encoding="utf-8") as srt_file:
                    for index, (text, start, end) in enumerate(subtitles, start=1):
                        srt_file.write(f"{index}\n{self.format_timestamp(start)} --> {self.format_timestamp(end)}\n{text}\n\n")
                logging.info("SRT file successfully saved to: %s", output_srt_path)
            else:
                logging.warning("No subtitles generated. Creating empty SRT file.")
                open(output_srt_path, "w", encoding="utf-8").close()
        except Exception as exc:
            logging.error("Transcription failed: %s", exc)
            raise

    def get_srt_blob_name(self, input_blob_name: str) -> str:
        base_name = os.path.splitext(input_blob_name.removeprefix("inbound/"))[0]
        return f"{base_name}.{self.config.blob_srt_language}.srt"

    @staticmethod
    def read_srt_contents(srt_path: str) -> str:
        if not os.path.exists(srt_path):
            return ""
        with open(srt_path, "r", encoding="utf-8") as srt_file:
            return srt_file.read()
