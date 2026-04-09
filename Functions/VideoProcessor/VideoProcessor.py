import logging
import azure.functions as func

from .Models.video_processing_config import VideoProcessorConfig
from .Services.video_processor_service import VideoProcessorService


def main(blob: func.InputStream) -> None:
    config = VideoProcessorConfig.from_env()
    try:
        processor = VideoProcessorService(config)
        processor.run(blob)
    except Exception as exc:
        logging.error("VideoProcessor failed: %s", exc)
        raise
