import logging
import azure.functions as func
import os
import praw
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
    Download a video from various platforms (including Twitch clips) using yt-dlp.
    
    Args:
        url (str): URL of the video to download
        output_path (str): Path where the video will be saved
    """
    try:
        logging.info(f"Downloading video from {url}...")
        
        ydl_opts = {
            'outtmpl': output_path,
            # Use best format but limit resolution
            'format': 'best[height<=720]',
            
            # Post-processing to ensure consistent output
            'postprocessor_args': [
                '-vf', 'scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2',
                '-preset', 'medium'
            ],
            
            'postprocessors': [{
                'key': 'FFmpegVideoConvertor',
                'preferedformat': 'mp4',
            }],
            
            # Add user agent to avoid platform restrictions
            'http_headers': {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
            },
            
            'progress_hooks': [lambda d: logging.info(f"Downloaded {d['_percent_str']} of the video")]
        }
        
        with YoutubeDL(ydl_opts) as ydl:
            # First, try to get info to check available formats
            try:
                info = ydl.extract_info(url, download=False)
                logging.info(f"Found video: {info.get('title', 'Untitled')}")
            except Exception as e:
                logging.warning(f"Couldn't extract info: {e}")
                
            # Proceed with download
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
