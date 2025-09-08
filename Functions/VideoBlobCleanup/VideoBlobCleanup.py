import logging
import os
from datetime import datetime, timedelta, timezone

import azure.functions as func
from azure.storage.blob import BlobServiceClient

storage_connection_string = os.getenv("AzureWebJobsStorage")
inbound_container_name = os.getenv("inboundBlobStorage")
outbound_container_name = os.getenv("outboundBlobStorage")
captions_container_name = os.getenv('captionsBlobStorage')

def _cleanup_container(service: BlobServiceClient, container_name: str, label: str, cutoff) -> None:
    logging.info(f"Starting {label} blob cleanup (≥ 1 hour old).")

    try:
        container = service.get_container_client(container_name)

        deleted = 0
        scanned = 0

        for blob in container.list_blobs():  # tz-aware UTC last_modified
            scanned += 1
            if getattr(blob, "last_modified", None) and blob.last_modified <= cutoff:
                try:
                    container.delete_blob(blob.name, delete_snapshots="include")
                    deleted += 1
                    logging.info(f"[{label}] Deleted: {blob.name} (last_modified={blob.last_modified.isoformat()})")
                except Exception as e:
                    logging.exception(f"[{label}] Failed to delete {blob.name}: {e}")

        logging.info(
            f"[{label}] Cleanup complete. Scanned={scanned}, Deleted={deleted}, "
            f"Cutoff={cutoff.isoformat()}."
        )

    except Exception as e:
        logging.exception(f"[{label}] Cleanup failed: {e}")

def main(mytimer: func.TimerRequest) -> None:
    if not storage_connection_string:
        logging.error("Missing env var: AzureWebJobsStorage.")
        return

    service = BlobServiceClient.from_connection_string(storage_connection_string)
    cutoff = datetime.now(timezone.utc) - timedelta(hours=1)

    # Inbound first
    if inbound_container_name:
        _cleanup_container(service, inbound_container_name, "inbound", cutoff)
    else:
        logging.error("Missing env var: inboundBlobStorage.")

    # Then outbound
    if outbound_container_name:
        _cleanup_container(service, outbound_container_name, "outbound", cutoff)
    else:
        logging.info("Skipping outbound: outboundBlobStorage not set.")

    # Then captions
    if captions_container_name:
        _cleanup_container(service, captions_container_name, "captions", cutoff)
    else:
        logging.info("Skipping outbound: outboundBlobStorage not set.")