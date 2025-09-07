import logging
import requests
import time
import azure.functions as func
import os
from urllib.parse import quote
import datetime
from azure.storage.blob import BlobServiceClient

storage_connection_string = os.getenv('AzureWebJobsStorage')
captions_container_name = os.getenv('captionsBlobStorage')


def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)

def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)

def upload_instagram_reel(access_token, instagram_account_id, video_url, caption):
    # Step 1: Create a container for the Reel
    container_endpoint = f"https://graph.facebook.com/v21.0/{instagram_account_id}/media"
    container_params = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "access_token": access_token
    }
    container_response = requests.post(container_endpoint, params=container_params)
    
    if container_response.status_code != 200:
        return f"Error creating container: {container_response.status_code}, {container_response.text}"
    
    container_id = container_response.json()['id']
    
    # Step 2: Poll until the video is processed or timeout occurs
    publish_endpoint = f"https://graph.facebook.com/v21.0/{instagram_account_id}/media_publish"
    publish_params = {
        "creation_id": container_id,
        "access_token": access_token
    }
    
    # Polling configuration
    max_wait_time = 500  # seconds
    interval = 5  # seconds
    elapsed_time = 0

    while elapsed_time < max_wait_time:
        publish_response = requests.post(publish_endpoint, params=publish_params)
        
        # If publishing is successful, return success message
        if publish_response.status_code == 200:
            return f"Reel published successfully. Media ID: {publish_response.json()['id']}"
        
        # Wait for the next interval before retrying
        time.sleep(interval)
        elapsed_time += interval
    
    # If we exceed max_wait_time, return a timeout error
    return "Error: Timeout waiting for video processing."


def retrieve_caption(blob_name, container_client):
    # use the blob name as an index to retrieve the caption
    try:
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
        base = os.path.splitext(os.path.basename(blob_name))[0]
        hashtags = os.getenv("defaultHashtags", "")
        fallback = f"{base} {hashtags}".strip()
        return fallback

def main(blob: func.InputStream):
    # Check blob age
    blob_metadata = blob.metadata
    last_modified = blob_metadata.get('LastModified')
    
    if last_modified:
        # Convert last_modified to datetime
        last_modified_time = datetime.datetime.fromisoformat(last_modified.replace('Z', '+00:00'))
        current_time = datetime.datetime.now(datetime.timezone.utc)
        time_difference = current_time - last_modified_time

        # Stop processing if blob is older than 5 minutes
        if time_difference > datetime.timedelta(minutes=5):
            logging.info(f"Blob {blob.name} is {time_difference} old. Skipping processing.")
            return
        
    logging.info(f"Processing blob\nName: {blob.name}\nSize: {blob.length} bytes")

    access_token = os.getenv('InstagramAccessToken')
    instagram_account_id = os.getenv('InstagramAccountId')
    storage_account = os.getenv('StorageAccountName')

    # Get the name of the uploaded blob
    blob_name = blob.name.split('/')[-1]
    processed_blob_name = quote(blob_name)
    video_url = f"https://{storage_account}.blob.core.windows.net/outbound/{processed_blob_name}"

    # Generate caption
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return
    
    blob_name_with_txt_suffix = os.path.splitext(blob_name)[0] + ".txt"

    captions_container_client = get_container_client(blob_service_client, captions_container_name)

    # Read and process the tags
    retrieved_caption = retrieve_caption(blob_name_with_txt_suffix, captions_container_client)

        
     # Ensure the caption does not exceed Instagram's character limit
    if len(retrieved_caption) > 2200:
        caption = retrieved_caption[:2196] + "..."  # Truncate and append ellipsis
    else:
        caption = retrieved_caption

    logging.info(f"Final caption: '{caption}'")

    if not access_token or not instagram_account_id or not video_url or not caption:
        logging.error("Missing access_token, instagram_account_id, video_url, or caption.")
        return

    # Call the upload function
    result = upload_instagram_reel(access_token, instagram_account_id, video_url, caption)
    
    logging.info(result)