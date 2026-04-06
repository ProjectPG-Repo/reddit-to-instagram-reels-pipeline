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
    font_blob_name: str = "Roobert-Bold.otf"
    emoji_font_blob_name: str = "seguiemj.ttf"
    logo_blob_name: str = "trans-logo.png"
    font_size: int = 48
    default_caption_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultCaptionColor", "255,255,255").split(','))))
    default_subtitle_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultSubtitleColor", "255,235,59").split(','))))
    default_reel_background_color: Tuple[int, int, int] = field(default_factory=lambda: tuple(map(int, os.getenv("DefaultReelBackgroundColor", "100,65,165").split(','))))

    @classmethod
    def from_env(cls) -> "VideoProcessorConfig":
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
