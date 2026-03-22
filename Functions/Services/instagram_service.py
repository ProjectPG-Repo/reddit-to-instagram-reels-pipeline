import logging
import os
import time
import requests
from typing import Iterator

from Models.reel_upload_config import ReelUploadConfig
from Services.blob_service import BlobService
from Services.retry import with_retry


GRAPH_API_BASE = os.getenv("InstagramGraphApiBase", "https://graph.facebook.com/v21.0")
MAX_CAPTION_LENGTH = int(os.getenv("InstagramMaxCaptionLength", "2200"))
MAX_WAIT_TIME = int(os.getenv("InstagramMaxWaitTime", "600"))  # seconds
POLL_INTERVAL = int(os.getenv("InstagramPollInterval", "10"))  # seconds
MAX_RETRIES = int(os.getenv("InstagramMaxRetries", "3"))
BACKOFF_BASE = int(os.getenv("InstagramBackoffBase", "2"))
MAX_NETWORK_RETRIES = int(os.getenv("InstagramMaxNetworkRetries", "5"))

_ALREADY_PUBLISHED_MSG = "Reel already published (skipped duplicate upload)."


def _poll_attempts(max_wait: int, base_interval: int) -> Iterator[int]:
    """Yield elapsed time at each poll attempt, up to max_wait seconds."""
    elapsed = 0
    while elapsed < max_wait:
        yield elapsed
        time.sleep(base_interval)
        elapsed += base_interval


class InstagramService:
    def __init__(self, config: ReelUploadConfig, blob_service: BlobService | None = None):
        self.config = config
        self.config.caption = self._truncate_caption(self.config.caption)
        self.blob_service = blob_service
        self._auth_headers = {
            "Authorization": f"Bearer {config.access_token}",
            "Content-Type": "application/json",
        }

    def _truncate_caption(self, caption: str) -> str:
        if len(caption) > MAX_CAPTION_LENGTH:
            logging.warning("Caption exceeds 2200 characters; truncating.")
            return caption[:2196] + "..."
        return caption

    def upload_reel(self) -> str:
        result = self._resolve_container_id()

        if result is None:
            return "Error: Failed to create media container."

        if result == _ALREADY_PUBLISHED_MSG:
            logging.info("Skipping upload — reel was already published for this idempotency key.")
            return _ALREADY_PUBLISHED_MSG

        container_id = result

        ready, error = self._wait_for_processing(container_id)
        if not ready:
            return error

        return self._publish_reel(container_id)

    def _resolve_container_id(self) -> str | None:
        """
        Return an existing container ID for this idempotency key if one exists,
        otherwise create a new one and persist it.

        Returns:
            - A container ID string to proceed with
            - _ALREADY_PUBLISHED_MSG if the reel was already published (caller should no-op)
            - None if container creation failed
        """
        idempotency_key = self.config.idempotency_key

        if idempotency_key and self.blob_service:
            existing = self.blob_service.get_container_id(idempotency_key)
            if existing:
                container_id, status = existing
                if status == "PUBLISHED":
                    return _ALREADY_PUBLISHED_MSG
                return container_id

        container_id = self._create_media_container()

        if container_id and idempotency_key and self.blob_service:
            self.blob_service.save_container_id(idempotency_key, container_id)

        return container_id

    def _create_media_container(self) -> str | None:
        endpoint = f"{GRAPH_API_BASE}/{self.config.instagram_account_id}/media"
        params = {
            "media_type": "REELS",
            "video_url": self.config.video_url,
            "caption": self.config.caption,
        }

        @with_retry(
            max_retries=MAX_RETRIES,
            retryable_exceptions=(requests.exceptions.RequestException,),
            retryable_status_codes=(500, 502, 503, 504),
            label="create media container",
        )
        def _call():
            return requests.post(endpoint, params=params, headers=self._auth_headers)

        response = _call()

        if response is None:
            logging.error("Create media container failed — no response after retries.")
            return None

        if response.status_code == 200:
            container_id = response.json().get("id")
            logging.info(f"Media container created with ID: {container_id}")
            return container_id

        # Surface the specific failure reason rather than swallowing it
        try:
            error_detail = response.json().get("error", {}).get("message", response.text)
        except Exception:
            error_detail = response.text

        logging.error(f"Create media container failed ({response.status_code}): {error_detail}")
        return None

    def _wait_for_processing(self, container_id: str) -> tuple[bool, str]:
        """
        Poll until the container is FINISHED or a terminal error occurs.

        Returns:
            (True, "") on success.
            (False, "Error: <reason>") on any failure, with a meaningful message
            describing the actual cause rather than a generic timeout message.
        """
        endpoint = f"{GRAPH_API_BASE}/{container_id}"
        params = {"fields": "status_code"}
        consecutive_network_errors = 0

        for elapsed in _poll_attempts(MAX_WAIT_TIME, POLL_INTERVAL):
            try:
                response = requests.get(endpoint, params=params, headers=self._auth_headers)
                consecutive_network_errors = 0
            except requests.exceptions.RequestException as e:
                consecutive_network_errors += 1
                if consecutive_network_errors >= MAX_NETWORK_RETRIES:
                    logging.error(f"Too many network errors polling status ({consecutive_network_errors}): {e}")
                    return False, f"Error: Network error polling status: {e}"
                logging.warning(f"Network error polling status (attempt {consecutive_network_errors}/{MAX_NETWORK_RETRIES}): {e}")
                continue

            match response.status_code:
                case 200:
                    status = response.json().get("status_code")
                    logging.info(f"Container status: {status} ({elapsed}s elapsed)")
                    match status:
                        case "FINISHED":
                            return True, ""
                        case "ERROR":
                            logging.error("Instagram reported an error processing the video.")
                            return False, "Error: Instagram reported an error processing the video."
                        case "IN_PROGRESS" | "PUBLISHED":
                            pass
                        case _:
                            logging.warning(f"Unexpected container status: {status}")

                case 400:
                    logging.error(f"Bad request polling status — likely invalid container ID: {response.text}")
                    return False, f"Error: Bad request polling status — invalid container ID."

                case 401:
                    logging.error("Unauthorised — access token may be expired or invalid.")
                    return False, "Error: Unauthorised — access token may be expired or invalid."

                case 429:
                    retry_after = int(response.headers.get("Retry-After", POLL_INTERVAL * 2))
                    actual_wait = min(retry_after, MAX_WAIT_TIME - elapsed)
                    logging.warning(f"Rate limited. Waiting {actual_wait}s before retrying.")
                    time.sleep(actual_wait)

                case 500 | 502 | 503 | 504:
                    logging.warning(f"Server error ({response.status_code}) polling status — will retry.")

                case _:
                    logging.warning(f"Unexpected response polling status: {response.status_code}, {response.text}")

        logging.error("Timed out waiting for video to finish processing.")
        return False, "Error: Timed out waiting for video to finish processing."

    def _publish_reel(self, container_id: str) -> str:
        endpoint = f"{GRAPH_API_BASE}/{self.config.instagram_account_id}/media_publish"
        params = {"creation_id": container_id}

        @with_retry(
            max_retries=MAX_RETRIES,
            retryable_exceptions=(requests.exceptions.RequestException,),
            retryable_status_codes=(500, 502, 503, 504),
            abort_status_codes=(400, 401, 403),
            label="publish reel",
        )
        def _call():
            return requests.post(endpoint, params=params, headers=self._auth_headers)

        response = _call()

        if response is None:
            logging.warning(f"No response received after {MAX_RETRIES} attempts — verifying container status.")
            return self._verify_publish_status(container_id)

        if response.status_code == 200:
            self._mark_published(container_id)
            media_id = response.json().get("id")
            logging.info(f"Reel published successfully. Media ID: {media_id}")
            return f"Reel published successfully. Media ID: {media_id}"

        error_detail = response.json().get("error", {}).get("message", response.text)
        logging.warning(f"Unexpected publish response ({response.status_code}): {error_detail} — verifying container status.")
        return self._verify_publish_status(container_id)

    def _verify_publish_status(self, container_id: str) -> str:
        endpoint = f"{GRAPH_API_BASE}/{container_id}"
        params = {"fields": "status_code"}
        try:
            response = requests.get(endpoint, params=params, headers=self._auth_headers, timeout=10)
            if response.status_code == 200:
                status = response.json().get("status_code")
                if status == "PUBLISHED":
                    self._mark_published(container_id)
                    return "Reel published successfully (verified via status check)."
                elif status == "ERROR":
                    return f"Error: Container {container_id} is in ERROR state."
        except requests.exceptions.RequestException as e:
            logging.error(f"Failed to verify publish status: {e}")

        return (
            f"Error: Publish result unknown for container {container_id}. "
            "Please verify on Instagram before retrying to avoid duplicate posts."
        )

    def _mark_published(self, container_id: str) -> None:
        """Update the tracking record to PUBLISHED if idempotency tracking is active."""
        if self.config.idempotency_key and self.blob_service:
            self.blob_service.mark_container_published(self.config.idempotency_key, container_id)
