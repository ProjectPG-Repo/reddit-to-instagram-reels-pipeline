import logging
import azure.functions as func
import os
import praw
import subprocess
from azure.storage.blob import BlobServiceClient
import tempfile
from yt_dlp import YoutubeDL

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

subreddit = reddit.subreddit('livestreamfail')

def find_first_video_post(subreddit):
    """Find the first video post in the subreddit."""
    for post in subreddit.top(limit=3, time_filter='day'):
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com"]):
            logging.info(f"Found a video post:")
            logging.info(f"Title: {post.title}")
            logging.info(f"URL: {post.url}")
            return post
    return None

def download_video(url, output_path):
    """
    Download a video from the given URL using yt-dlp.
    """
    try:
        logging.info("Downloading the video using yt-dlp (Python API)...")
        ydl_opts = {'outtmpl': output_path}
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        logging.info(f"Video downloaded successfully as '{output_path}'")
    except Exception as e:
        logging.error(f"Failed to download the video: {e}")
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

def main(req: func.HttpRequest) -> func.HttpResponse:
    # Initialize Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return func.HttpResponse("Blob service initialization failed.", status_code=500)

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)

    post = find_first_video_post(subreddit)
    if post:
        try:
            with tempfile.TemporaryDirectory() as temp_dir:
                video_file_path = os.path.join(temp_dir, "video.mp4")

                # Download the video
                download_video(post.url, video_file_path)

                # Use the title of the post as the blob name
                sanitized_title = post.title.replace("/", "-").replace("\\", "-")  # Sanitize the title for file name
                blob_name = f"{sanitized_title}.mp4"

                # Upload the video to Azure Blob Storage
                upload_to_blob(inbound_container_client, video_file_path, blob_name)

            return func.HttpResponse(
                f"Video downloaded and uploaded successfully:\nTitle: {post.title}\nURL: {post.url}\nBlob Name: {blob_name}",
                status_code=200
            )
        except Exception as e:
            logging.error(f"An error occurred: {e}")
            return func.HttpResponse("An error occurred during video processing.", status_code=500)
    else:
        return func.HttpResponse("No video posts found.", status_code=404)
