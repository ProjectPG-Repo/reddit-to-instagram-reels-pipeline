import logging
import os
import azure.functions as func

from .Services.uploader_service import UploaderService


def main(blob: func.InputStream):
    blob_name = blob.name.split("/")[-1]
    logging.info(f"Processing blob: '{blob_name}'")

    raw_extensions = os.getenv("SupportedVideoExtensions")
    if not raw_extensions:
        logging.warning(
            "Environment variable 'SupportedVideoExtensions' is not set — all file types will be processed."
        )

    supported_extensions = {ext.strip().lower() for ext in raw_extensions.split(",") if ext.strip()} if raw_extensions else set()

    _, ext = os.path.splitext(blob_name)
    if supported_extensions and ext.lower() not in supported_extensions:
        logging.info(f"Skipping '{blob_name}' — unsupported file type '{ext}'.")
        return

    uploader = UploaderService()
    result = uploader.run(blob_name)
    logging.info(result)

    if result.startswith("Error:"):
        raise RuntimeError(result)