import logging
import os
from urllib.parse import quote

from Services.blob_service import BlobService
from Services.instagram_service import InstagramService
from Models.reel_upload_config import ReelUploadConfig


class UploaderService:
    def __init__(self):
        self.access_token = os.getenv("InstagramAccessToken")
        self.instagram_account_id = os.getenv("InstagramAccountId")
        self.storage_account = os.getenv("StorageAccountName")
        self.connection_string = os.getenv("AzureWebJobsStorage")
        self.captions_container = os.getenv("captionsBlobStorage")
        self.video_container = os.getenv("VideoContainerName", "outbound")

    def run(self, blob_name: str) -> str:
        missing_env = [name for name, value in {
            "captionsBlobStorage": self.captions_container,
            "StorageAccountName": self.storage_account,
        }.items() if not value]

        if missing_env:
            error_msg = f"Missing required environment variables: {', '.join(missing_env)}"
            logging.error(error_msg)
            raise ValueError(error_msg)

        video_url = self._build_video_url(blob_name)

        try:
            blob_service = BlobService(self.connection_string)
        except ValueError as e:
            logging.error(f"Failed to initialize Blob Service: {e}")
            raise

        caption_blob_name = os.path.splitext(blob_name)[0] + ".txt"
        caption = blob_service.retrieve_caption(caption_blob_name, self.captions_container)

        # blob_name is a stable, natural idempotency key — it uniquely identifies this upload attempt
        # (same blob re-triggered = same video, so reusing the container is correct behaviour)
        idempotency_key = os.path.splitext(blob_name)[0]

        config = ReelUploadConfig(
            access_token=self.access_token,
            instagram_account_id=self.instagram_account_id,
            video_url=video_url,
            caption=caption,
            idempotency_key=idempotency_key,
        )

        missing = config.missing_fields()
        if missing:
            error_msg = f"Missing required config fields: {', '.join(missing)}"
            logging.error(error_msg)
            raise ValueError(error_msg)

        logging.info(f"Final caption: '{config.caption}'")

        instagram_service = InstagramService(config, blob_service=blob_service)
        return instagram_service.upload_reel()

    def _build_video_url(self, blob_name: str) -> str:
        processed = quote(blob_name)
        return f"https://{self.storage_account}.blob.core.windows.net/{self.video_container}/{processed}"
