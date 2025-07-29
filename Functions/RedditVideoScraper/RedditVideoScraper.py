import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
import sys
import subprocess
import re


storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')


reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)


def download_reddit_video(post_url, output_path):
    """
    Download a Reddit video using yt-dlp subprocess (like your working local script).
    
    Args:
        post_url (str): Reddit post URL
        output_path (str): Path where to save the video
    """
    try:
        logging.info(f"Downloading Reddit video from {post_url}...")
        
        # Use subprocess to call yt-dlp directly as executable
        cmd = [
            sys.executable,
            '-m', 'yt_dlp',
            '-f', 'bestvideo+bestaudio/best',
            '--merge-output-format', 'mp4',
            '-o', output_path,
            post_url
        ]
        
        logging.info("Running yt-dlp subprocess...")
        result = subprocess.run(cmd, capture_output=True, text=True)
        
        if result.returncode == 0:
            logging.info(f"Reddit video downloaded successfully as '{output_path}'")
        else:
            logging.error(f"yt-dlp subprocess failed: {result.stderr}")
            raise Exception(f"yt-dlp failed: {result.stderr}")
            
    except Exception as e:
        logging.error(f"Failed to download Reddit video: {e}")
        raise


def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)


def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)


def upload_to_blob(container_client, file_path, blob_name):
    """Upload a file to Azure Blob Storage."""
    try:
        with open(file_path, "rb") as data:
            container_client.upload_blob(name=blob_name, data=data, overwrite=True)
        logging.info(f"File uploaded to blob storage as '{blob_name}'")
    except Exception as e:
        logging.error(f"Failed to upload file to blob storage: {e}")
        raise


def sanitize_title(title):
    """
    Sanitize the title for use as a filename.
    
    Args:
        title (str): Original title
        
    Returns:
        str: Sanitized title
    """
    # Remove invalid filename characters
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        title = title.replace(char, '')
    return title.strip()


def main(RedditVideoScraperTimer: func.TimerRequest) -> None:
    # Hardcoded Reddit post URL for POC
    reddit_post_url = 'https://www.reddit.com/r/LivestreamFail/comments/1mcaaih/chess_streamer_tyler1_hosts_chess_esports_world/'
    
    # Initialize Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    
    try:
        # Get submission details
        submission = reddit.submission(url=reddit_post_url)
        logging.info(f"Processing Reddit post: {submission.title} (ID: {submission.id})")
        
        # Check if this video has already been processed
        sanitized_title = sanitize_title(submission.title)
        blob_name = f"{sanitized_title}.mp4"
        
        # Get list of existing blob filenames to avoid duplicates
        existing_blobs = [blob.name.split('/')[-1] for blob in inbound_container_client.list_blobs()]
        if blob_name in existing_blobs:
            logging.info(f"Video already processed: {submission.title}")
            return
        
        with tempfile.TemporaryDirectory() as temp_dir:
            # Create output file path
            video_file_path = os.path.join(temp_dir, f"{submission.id}.mp4")
            
            # Download the Reddit video
            download_reddit_video(reddit_post_url, video_file_path)
            
            # Upload the video to Azure Blob Storage
            upload_to_blob(inbound_container_client, video_file_path, blob_name)
            
            logging.info(f"Successfully processed and uploaded: {submission.title}")
            
    except Exception as e:
        logging.error(f"Error processing Reddit video: {e}")
        raise