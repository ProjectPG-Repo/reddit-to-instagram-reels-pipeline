import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
from yt_dlp import YoutubeDL
from moviepy import VideoFileClip, AudioFileClip


storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
cookie_container_name = os.getenv('cookieBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

# Hardcoded Reddit post URL for POC
REDDIT_POST_URL = 'https://www.reddit.com/r/LivestreamFail/comments/1mcaaih/chess_streamer_tyler1_hosts_chess_esports_world/'


def sanitize_title(title):
    """
    Sanitize the title for use as a filename.
    
    Args:
        title (str): Original title
        
    Returns:
        str: Sanitized title
    """
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        title = title.replace(char, '')
    return title.strip()

def download_cookie_file(blob_service_client):
    """
    Downloads the reddit_cookies.txt file from the 'cookies' container to a local temp path.
    """
    try:
        cookie_blob = blob_service_client.get_blob_client(container=cookie_container_name, blob="reddit_cookies.txt")
        local_cookie_path = os.path.join(tempfile.gettempdir(), "reddit_cookies.txt")
        with open(local_cookie_path, "wb") as f:
            f.write(cookie_blob.download_blob().readall())
        logging.info(f"Downloaded reddit_cookies.txt to {local_cookie_path}")
        return local_cookie_path
    except Exception as e:
        logging.error(f"Failed to download cookie file from blob: {e}")
        raise

def download_reddit_stream(post_url, output_path, stream_type, cookie_file_path):
    """
    Download video or audio stream from Reddit post using yt-dlp.
    
    Args:
        post_url (str): Reddit post URL
        output_path (str): Path where to save the downloaded file
        stream_type (str): Type of stream to download ('bestvideo' or 'bestaudio')
    """
    logging.info(f"Downloading {stream_type} from {post_url}...")
    
    ydl_opts = {
        'outtmpl': output_path,
        'format': stream_type,
        'cookiefile': cookie_file_path,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0'
        }
    }
    try:
        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([post_url])
        logging.info(f"Downloaded {stream_type} to '{output_path}'")
    except Exception as e:
        logging.error(f"Failed to download {stream_type}: {e}")
        raise


def combine_audio_video(video_path, audio_path, output_path):
    """
    Combine separate video and audio files into a single MP4 file.
    
    Args:
        video_path (str): Path to video file
        audio_path (str): Path to audio file
        output_path (str): Path for the combined output file
    """
    logging.info("Combining video and audio...")
    
    try:
        with VideoFileClip(video_path) as video_clip, AudioFileClip(audio_path) as audio_clip:
            final_clip = video_clip.with_audio(audio_clip)
            final_clip.write_videofile(output_path, codec='libx264', audio_codec='aac', verbose=False, logger=None)
            final_clip.close()
        
        logging.info(f"Final video saved as '{output_path}'")
    except Exception as e:
        logging.error(f"Failed to combine audio and video: {e}")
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


def main(RedditVideoScraperTimer: func.TimerRequest) -> None:
    logging.info("RedditVideoScraper function started")
    
    # Initialize Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    
    try:
        # Get Reddit submission details
        submission = reddit.submission(url=REDDIT_POST_URL)
        sanitized_title = sanitize_title(submission.title)
        blob_name = f"{sanitized_title}.mp4"
        
        # Check if already processed
        existing_blobs = [blob.name.split('/')[-1] for blob in inbound_container_client.list_blobs()]
        if blob_name in existing_blobs:
            logging.info(f"Video already exists in blob storage: {blob_name}")
            return
        
        # Use temporary directory for file processing
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = os.path.join(temp_dir, f"{submission.id}_video.mp4")
            audio_path = os.path.join(temp_dir, f"{submission.id}_audio.m4a")
            final_output_path = os.path.join(temp_dir, f"{sanitized_title}.mp4")

            cookie_file_path = download_cookie_file(blob_service_client)
            
            # Download video and audio streams separately
            download_reddit_stream(REDDIT_POST_URL, video_path, 'bestvideo', cookie_file_path)
            download_reddit_stream(REDDIT_POST_URL, audio_path, 'bestaudio', cookie_file_path)
            
            # Combine audio and video
            combine_audio_video(video_path, audio_path, final_output_path)
            
            # Upload to blob storage
            upload_to_blob(inbound_container_client, final_output_path, blob_name)
            
            logging.info(f"Successfully processed and uploaded: {submission.title}")
            
    except Exception as e:
        logging.error(f"Error processing Reddit video: {e}")
        raise