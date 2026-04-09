import logging
import os
import time
from azure.storage.blob import BlobServiceClient


class BlobService:
    def __init__(self, connection_string: str):
        if not connection_string:
            logging.error("Azure Blob Storage connection string is missing.")
            raise ValueError("Azure Blob Storage connection string is missing.")
        self.client = BlobServiceClient.from_connection_string(connection_string)

    def get_container_client(self, container_name: str):
        return self.client.get_container_client(container_name)

    def download_blob_from_input_stream(self, blob, file_path: str, retries: int = 3, delay: int = 5) -> bool:
        attempt = 0
        while attempt < retries:
            try:
                os.makedirs(os.path.dirname(file_path), exist_ok=True)
                with open(file_path, "wb") as file_handle:
                    file_handle.write(blob.read())
                logging.info("Blob downloaded successfully.")
                return True
            except Exception as exc:
                attempt += 1
                logging.warning(f"Attempt {attempt} to download blob failed: {exc}")
                if attempt < retries:
                    logging.info(f"Retrying download in {delay} seconds...")
                    time.sleep(delay)
                else:
                    logging.error("Failed to download blob after all retries.")
        return False

    def download_blob(self, container_client, blob_name: str, download_path: str) -> None:
        blob_client = container_client.get_blob_client(blob_name)
        if not blob_client.exists():
            raise FileNotFoundError(f"Blob '{blob_name}' not found in container.")

        with open(download_path, "wb") as file_handle:
            file_handle.write(blob_client.download_blob().readall())
        logging.info("Blob downloaded successfully to %s", download_path)

    def upload_file(self, container_client, file_path: str, blob_name: str) -> None:
        with open(file_path, "rb") as data:
            container_client.upload_blob(name=blob_name, data=data, overwrite=True)
        logging.info("Uploaded file '%s' to blob '%s'", file_path, blob_name)

    def upload_text(self, container_client, blob_name: str, text: str) -> None:
        container_client.upload_blob(name=blob_name, data=text.encode("utf-8"), overwrite=True)
        logging.info("Uploaded text blob '%s'", blob_name)

    def delete_blob(self, container_client, blob_name: str) -> None:
        try:
            blob_client = container_client.get_blob_client(blob_name)
            blob_client.delete_blob()
            logging.info("Deleted blob '%s'", blob_name)
        except Exception as exc:
            logging.error("Failed to delete blob '%s': %s", blob_name, exc)
