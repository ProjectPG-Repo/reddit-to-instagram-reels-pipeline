import os
from dataclasses import dataclass, field
from typing import Tuple


@dataclass
class VideoProcessorConfig:
    storage_connection_string: str
    inbound_container_name: str
    outbound_container_name: str
    font_container_name: str
    logo_container_name: str
    captions_container_name: str
    srt_blob_container_name: str
    ai_generated_subtitles: bool
    blob_srt_language: str
    speech_key: str
    speech_service_region: str
    openai_endpoint: str
    openai_key: str
    openai_api_version: str
    openai_deployment: str
    font_blob_name: str = field(default_factory=lambda: os.getenv("FontBlobName", "Roobert-Bold.otf"))
    emoji_font_blob_name: str = field(default_factory=lambda: os.getenv("EmojiFontBlobName", "seguiemj.ttf"))
    logo_blob_name: str = field(default_factory=lambda: os.getenv("LogoBlobName", "trans-logo.png"))
    font_size: int = field(default_factory=lambda: int(os.getenv("DefaultSubtitleFontSize", "48")))
    caption_font_size: int = field(default_factory=lambda: int(os.getenv("DefaultCaptionFontSize", "100")))
    logo_height: int = field(default_factory=lambda: int(os.getenv("LogoHeight", "280")))
    video_target_aspect_ratio: float = field(default_factory=lambda: (lambda v=os.getenv("VideoTargetAspectRatio", "9:16"): float(v) if ":" not in v else float(v.split(":", 1)[0]) / float(v.split(":", 1)[1]))())
    ffmpeg_preset: str = field(default_factory=lambda: os.getenv("FFMpegPreset", "ultrafast"))
    video_bitrate: str = field(default_factory=lambda: os.getenv("VideoOutputBitrate", "1000k"))
    audio_codec: str = field(default_factory=lambda: os.getenv("AudioCodec", "aac"))
    audio_bitrate: str = field(default_factory=lambda: os.getenv("AudioOutputBitrate", "96k"))
    caption_margin_ratio: float = field(default_factory=lambda: float(os.getenv("CaptionMarginRatio", "0.45")))
    caption_width_padding: int = field(default_factory=lambda: int(os.getenv("CaptionWidthPadding", "100")))
    subtitle_width_padding: int = field(default_factory=lambda: int(os.getenv("SubtitleWidthPadding", "80")))
    caption_base_image_height: int = field(default_factory=lambda: int(os.getenv("CaptionBaseImageHeight", "380")))
    subtitle_base_image_height: int = field(default_factory=lambda: int(os.getenv("SubtitleBaseImageHeight", "180")))
    line_spacing: int = field(default_factory=lambda: int(os.getenv("CaptionLineSpacing", "5")))
    emoji_scale_factor: float = field(default_factory=lambda: float(os.getenv("EmojiScaleFactor", "0.85")))
    supported_video_extensions: Tuple[str, ...] = field(default_factory=lambda: tuple(ext.strip().lower() for ext in os.getenv("SupportedVideoExtensions", ".mp4").split(",") if ext.strip()))
    default_caption_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultCaptionColor", "255,255,255").split(','))))
    default_subtitle_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultSubtitleColor", "255,235,59").split(','))))
    default_reel_background_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultReelBackgroundColor", "100,65,165").split(','))))

    @classmethod
    def from_env(cls) -> "VideoProcessorConfig":
        target_aspect_value = os.getenv("VideoTargetAspectRatio", "9:16")
        if ":" in target_aspect_value:
            width, height = target_aspect_value.split(":", 1)
            target_aspect = float(width) / float(height)
        else:
            target_aspect = float(target_aspect_value)

        return cls(
            storage_connection_string=os.getenv("AzureWebJobsStorage", ""),
            inbound_container_name=os.getenv("inboundBlobStorage", ""),
            outbound_container_name=os.getenv("outboundBlobStorage", ""),
            font_container_name=os.getenv("fontBlobStorage", ""),
            logo_container_name=os.getenv("logoBlobStorage", ""),
            captions_container_name=os.getenv("captionsBlobStorage", ""),
            srt_blob_container_name=os.getenv("srtBlobStorage", ""),
            ai_generated_subtitles=os.getenv("aiGeneratedSubtitles", "false").lower() == "true",
            blob_srt_language=os.getenv("blobSRTLanguage", "en"),
            speech_key=os.getenv("AzureSpeechServiceKey", ""),
            speech_service_region=os.getenv("SpeechServiceRegion", ""),
            openai_endpoint=os.getenv("OpenAIEndPoint", ""),
            openai_key=os.getenv("OpenAISubscriptionKey", ""),
            openai_api_version=os.getenv("OpenAIAPIVersion", ""),
            openai_deployment=os.getenv("OpenAIModel", ""),
            font_blob_name=os.getenv("FontBlobName", "Roobert-Bold.otf"),
            emoji_font_blob_name=os.getenv("EmojiFontBlobName", "seguiemj.ttf"),
            logo_blob_name=os.getenv("LogoBlobName", "trans-logo.png"),
            font_size=int(os.getenv("DefaultSubtitleFontSize", "48")),
            caption_font_size=int(os.getenv("DefaultCaptionFontSize", "100")),
            logo_height=int(os.getenv("LogoHeight", "280")),
            video_target_aspect_ratio=target_aspect,
            ffmpeg_preset=os.getenv("FFMpegPreset", "ultrafast"),
            video_bitrate=os.getenv("VideoOutputBitrate", "1000k"),
            audio_codec=os.getenv("AudioCodec", "aac"),
            audio_bitrate=os.getenv("AudioOutputBitrate", "96k"),
            caption_margin_ratio=float(os.getenv("CaptionMarginRatio", "0.45")),
            caption_width_padding=int(os.getenv("CaptionWidthPadding", "100")),
            subtitle_width_padding=int(os.getenv("SubtitleWidthPadding", "80")),
            caption_base_image_height=int(os.getenv("CaptionBaseImageHeight", "380")),
            subtitle_base_image_height=int(os.getenv("SubtitleBaseImageHeight", "180")),
            line_spacing=int(os.getenv("CaptionLineSpacing", "5")),
            emoji_scale_factor=float(os.getenv("EmojiScaleFactor", "0.85")),
            supported_video_extensions=tuple(ext.strip().lower() for ext in os.getenv("SupportedVideoExtensions", ".mp4").split(",") if ext.strip()),
        )

    def validate(self) -> None:
        required = {
            "AzureWebJobsStorage": self.storage_connection_string,
            "inboundBlobStorage": self.inbound_container_name,
            "outboundBlobStorage": self.outbound_container_name,
            "fontBlobStorage": self.font_container_name,
            "logoBlobStorage": self.logo_container_name,
            "captionsBlobStorage": self.captions_container_name,
            "srtBlobStorage": self.srt_blob_container_name,
        }

        if self.ai_generated_subtitles:
            required["AzureSpeechServiceKey"] = self.speech_key
            required["SpeechServiceRegion"] = self.speech_service_region

        missing = [name for name, value in required.items() if not value]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")
