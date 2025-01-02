import logging
import azure.functions as func
import os
import praw
import subprocess
from azure.storage.blob import BlobServiceClient
import tempfile
import uuid

# Create a unique temporary directory for this invocation
TEMP_DIR = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

storage_connection_string = os.getenv('AzureWebJobsStorage')
outbound_container_name = os.getenv('inboundBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

subreddit = reddit.subreddit('livestreamfail')

def find_first_video_post(subreddit):
    """Find the first video post in the subreddit."""
    for post in subreddit.top(limit=3, time_filter='day'):
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com"]):  # "v.redd.it" To add support for later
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
        print("Downloading the video using yt-dlp...")
        subprocess.run(["yt-dlp", "-o", output_path + ".mp4", url], check=True)
        print(f"Video downloaded successfully as '{output_path}'")
    except subprocess.CalledProcessError as e:
        print(f"Failed to download the video: {e}")

def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)

def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)

def main(req: func.HttpRequest) -> func.HttpResponse:
    post = find_first_video_post(subreddit)
    if post:
        return func.HttpResponse(
            f"Title: {post.title}\nURL: {post.url}",
            status_code=200
        )
    else:
        return func.HttpResponse(
            "No video posts found.",
            status_code=404
        )
