import logging
import os
from azure.storage.blob import BlobServiceClient


class BlobService:
    def __init__(self, connection_string: str):
        if not connection_string:
            logging.error("Azure Blob Storage connection string is missing.")
            raise ValueError("Azure Blob Storage connection string is missing.")
        self.client = BlobServiceClient.from_connection_string(connection_string)

    def get_container_client(self, container_name: str):
        return self.client.get_container_client(container_name)

    def get_processed_blobs(self, container_name: str) -> list[str]:
        """
        Get list of already processed blob names.

        Args:
            container_name: Name of the container to check

        Returns:
            List of blob names
        """
        container_client = self.get_container_client(container_name)
        return [blob.name.split('/')[-1] for blob in container_client.list_blobs()]

    def upload_file(self, container_name: str, file_path: str, blob_name: str) -> None:
        """
        Upload a file to Azure Blob Storage.

        Args:
            container_name: Target container name
            file_path: Local file path to upload
            blob_name: Name for the blob
        """
        try:
            container_client = self.get_container_client(container_name)
            with open(file_path, "rb") as data:
                container_client.upload_blob(name=blob_name, data=data, overwrite=True)
            logging.info(f"File uploaded to blob storage as '{blob_name}'")
        except Exception as e:
            logging.error(f"Failed to upload file to blob storage: {e}")
            raise

    def mark_as_processed(self, container_name: str, blob_name: str) -> None:
        """
        Mark a post as processed by uploading an empty marker file.

        Args:
            container_name: Container for processed markers
            blob_name: Name of the marker file
        """
        try:
            container_client = self.get_container_client(container_name)
            blob_client = container_client.get_blob_client(blob_name)
            blob_client.upload_blob(b"", overwrite=True)
            logging.info(f"Marked post as processed with blob: {blob_name}")
        except Exception as e:
            logging.error(f"Failed to mark post as processed: {e}")
            raise