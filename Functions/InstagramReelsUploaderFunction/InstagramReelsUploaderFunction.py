import logging
import requests
import time
import azure.functions as func
import os
from urllib.parse import quote
import random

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
    max_wait_time = 180  # seconds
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

def main(blob: func.InputStream):
    logging.info(f"Processing blob\nName: {blob.name}\nSize: {blob.length} bytes")

    access_token = os.getenv('InstagramAccessToken')
    instagram_account_id = os.getenv('InstagramAccountId')
    storage_account = os.getenv('StorageAccountName')

    # Get the name of the uploaded blob
    blob_name = blob.name.split('/')[-1]
    processed_blob_name = quote(blob_name)
    video_url = f"https://{storage_account}.blob.core.windows.net/outbound/{processed_blob_name}"
    blob_name_to_caption = blob_name.removesuffix('.mp4')

    # Read and process the tags
    tags = os.getenv('defaultHashtags', '').split()

    if tags:
        # Randomly select 10 tags
        selected_tags = random.sample(tags, min(10, len(tags)))  # Ensure we don't sample more than available
        selected_tags_string = ' '.join(selected_tags)
        
        # Construct caption
        caption_base = f"{blob_name_to_caption} {selected_tags_string}"
        
        # Ensure the caption does not exceed Instagram's character limit
        if len(caption_base) > 2200:
            caption = caption_base[:2196] + "..."  # Truncate and append ellipsis
        else:
            caption = caption_base
    else:
        caption = f"{blob_name_to_caption} #instagram #reels"  # Fallback if no tags are available
    
    # Log the caption for debugging
    logging.info(f"Generated caption: {caption}")

    if not access_token or not instagram_account_id or not video_url or not caption:
        logging.error("Missing access_token, instagram_account_id, video_url, or caption.")
        return

    # Call the upload function
    result = upload_instagram_reel(access_token, instagram_account_id, video_url, caption)
    
    logging.info(result)