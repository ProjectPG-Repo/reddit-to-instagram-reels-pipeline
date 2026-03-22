import logging
import os
import json
from datetime import datetime, timezone

from azure.storage.blob import BlobServiceClient
from azure.core.exceptions import ResourceNotFoundError, ResourceExistsError


CONTAINER_TRACKING_STORE = os.getenv("ReelContainerTrackingStore", "reel-container-tracking")


class BlobService:
    def __init__(self, connection_string: str):
        if not connection_string:
            logging.error("Azure Blob Storage connection string is missing.")
            raise ValueError("Azure Blob Storage connection string is missing.")
        self.client = BlobServiceClient.from_connection_string(connection_string)

    def get_container_client(self, container_name: str):
        return self.client.get_container_client(container_name)

    def retrieve_caption(self, blob_name: str, container_name: str) -> str:
        """Retrieve caption text from a blob, with fallback on failure."""
        try:
            container_client = self.get_container_client(container_name)
            blob_client = container_client.get_blob_client(blob_name)
            downloader = blob_client.download_blob()
            text = downloader.readall().decode("utf-8").strip()
            text = text.removeprefix("Caption: ")

            if text:
                logging.info(f"Retrieved caption from blob '{blob_name}'.")
                logging.info(f"Retrieved caption: '{text}'.")
                return text
            else:
                logging.warning(f"Blob '{blob_name}' is empty; using fallback.")
        except Exception as e:
            logging.error(f"Unexpected error reading caption blob '{blob_name}': {e}; using fallback.")

        return self._fallback_caption(blob_name)

    def _fallback_caption(self, blob_name: str) -> str:
        base = os.path.splitext(os.path.basename(blob_name))[0]
        hashtags = os.getenv("defaultHashtags", "")
        return f"{base} {hashtags}".strip()

    # --- Reel container tracking ---

    def save_container_id(self, idempotency_key: str, container_id: str) -> None:
        """
        Persist a newly created media container ID against an idempotency key.
        Stored as JSON so we can hold extra metadata (status, timestamps) alongside the ID.
        """
        blob_name = self._tracking_blob_name(idempotency_key)
        record = {
            "container_id": container_id,
            "status": "PENDING",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "idempotency_key": idempotency_key,
        }
        try:
            self._ensure_tracking_container()
            blob_client = self.client.get_blob_client(container=CONTAINER_TRACKING_STORE, blob=blob_name)
            blob_client.upload_blob(json.dumps(record), overwrite=True)
            logging.info(f"Saved container ID '{container_id}' for idempotency key '{idempotency_key}'.")
        except Exception as e:
            # Non-fatal — log and continue. Failing to save shouldn't block the upload.
            logging.error(f"Failed to save container ID for idempotency key '{idempotency_key}': {e}")

    def get_container_id(self, idempotency_key: str) -> tuple[str, str] | None:
        """
        Look up a previously created container ID for this idempotency key.
        Returns a (container_id, status) tuple if found, otherwise None.
        """
        blob_name = self._tracking_blob_name(idempotency_key)
        try:
            blob_client = self.client.get_blob_client(container=CONTAINER_TRACKING_STORE, blob=blob_name)
            data = blob_client.download_blob().readall()
            record = json.loads(data)
            container_id = record.get("container_id")
            status = record.get("status")
            logging.info(
                f"Found existing container ID '{container_id}' (status: {status}) "
                f"for idempotency key '{idempotency_key}'."
            )
            return (container_id, status)
        except ResourceNotFoundError:
            return None
        except Exception as e:
            logging.error(f"Failed to retrieve container ID for idempotency key '{idempotency_key}': {e}")
            return None

    def mark_container_published(self, idempotency_key: str, container_id: str) -> None:
        """
        Update the tracking record to mark the container as successfully published.
        Kept for auditing/debugging purposes rather than deleted.
        """
        blob_name = self._tracking_blob_name(idempotency_key)
        try:
            blob_client = self.client.get_blob_client(container=CONTAINER_TRACKING_STORE, blob=blob_name)
            data = blob_client.download_blob().readall()
            record = json.loads(data)
            record["status"] = "PUBLISHED"
            record["published_at"] = datetime.now(timezone.utc).isoformat()
            blob_client.upload_blob(json.dumps(record), overwrite=True)
            logging.info(f"Marked container '{container_id}' as PUBLISHED for idempotency key '{idempotency_key}'.")
        except Exception as e:
            # Non-fatal — the reel is published regardless; this is just a bookkeeping update.
            logging.error(f"Failed to mark container '{container_id}' as published: {e}")

    def _tracking_blob_name(self, idempotency_key: str) -> str:
        return f"{idempotency_key}.json"

    def _ensure_tracking_container(self) -> None:
        """Create the tracking blob container if it doesn't already exist."""
        try:
            container_client = self.client.get_container_client(CONTAINER_TRACKING_STORE)
            container_client.create_container()
            logging.info(f"Created tracking container '{CONTAINER_TRACKING_STORE}'.")
        except ResourceExistsError:
            pass  # Already exists — expected on all subsequent runs
        except Exception as e:
            # Unexpected error (e.g. permissions, misconfiguration) — log clearly so it's not silent
            logging.error(f"Failed to create tracking container '{CONTAINER_TRACKING_STORE}': {e}")
            raise
