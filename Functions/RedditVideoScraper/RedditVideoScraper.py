import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
import uuid
import shutil
from yt_dlp import YoutubeDL
from moviepy import VideoFileClip, AudioFileClip
from moviepy.video.fx.Resize import Resize

# Create a unique temporary directory for this invocation (following the working example)
TEMP_DIR = tempfile.mkdtemp(prefix=f"reddit_scraper_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
cookie_container_name = os.getenv('cookieBlobStorage')
already_processed_container_name = os.getenv('alreadyprocessedBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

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
    Downloads the reddit_cookies.txt file from the 'cookies' container to the temp directory.
    """
    try:
        cookie_blob = blob_service_client.get_blob_client(container=cookie_container_name, blob="reddit_cookies.txt")
        local_cookie_path = os.path.join(TEMP_DIR, "reddit_cookies.txt")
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
        cookie_file_path (str): Path to cookie file
    """
    logging.info(f"Downloading {stream_type} from {post_url}...")
    
    ydl_opts = {
        'outtmpl': output_path,
        'format': stream_type,
        'cookiefile': cookie_file_path,
        'http_headers': {
            'User-Agent': 'Mozilla/5.0'
        },
        # Force yt-dlp to use our temp directory
        'cachedir': TEMP_DIR,
        'writesubtitles': False,
        'writeautomaticsub': False,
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
        # Create temp audio file in our controlled temp directory (following working example pattern)
        with tempfile.NamedTemporaryFile(suffix='.m4a', delete=False, dir=TEMP_DIR) as temp_audio:
            temp_audio_path = temp_audio.name
        
        with VideoFileClip(video_path) as video_clip, AudioFileClip(audio_path) as audio_clip:
            final_clip = video_clip.with_audio(audio_clip)

            final_clip = final_clip.resized((1280, 720))

            # Use the same parameters as the working example
            final_clip.write_videofile(
                output_path, 
                codec='libx264', 
                audio_codec='aac',
                remove_temp=True,
                audio=True,
                threads=0,
                preset="veryfast",
                bitrate="2000k", 
                ffmpeg_params=["-pix_fmt", "yuv420p", "-b:a", "96k"],
                temp_audiofile=temp_audio_path  # Use the guaranteed writable temp audio file
            )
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
    
    try:
        # Initialize Blob Service Client
        blob_service_client = initialize_blob_service(storage_connection_string)
        if not blob_service_client:
            logging.error("Failed to initialize blob service.")
            return

        inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
        already_processed_container_client = get_container_client(blob_service_client, already_processed_container_name)
        existing_blobs = [blob.name.split('/')[-1] for blob in already_processed_container_client.list_blobs()]

        # Scrape top 20 posts from the day
        posts = reddit.subreddit("livestreamfail").top(limit=20, time_filter="day")

        # Track how many videos we've processed
        processed_count = 0
        max_count = 5  # Maximum number of v.redd.it videos to process

        for submission in posts:
            if processed_count >= max_count:
                break

            # Skip NSFW or low-score posts
            if submission.over_18 or submission.score < 200:
                continue

            # Skip non-v.redd.it posts
            if "v.redd.it" not in submission.url:
                continue

            sanitized_title = sanitize_title(submission.title)
            blob_name = f"{sanitized_title}.mp4"
            already_processed_blob_name =f"{sanitized_title}.txt"

            # Skip if already uploaded
            if already_processed_blob_name in existing_blobs:
                logging.info(f"Skipping already processed post: {submission.title}")
                continue
            else:
                # Upload the txt file to the alreadyprocessed container
                already_processed_blob_client = already_processed_container_client.get_blob_client(already_processed_blob_name)
                already_processed_blob_client.upload_blob(b"", overwrite=True)

            logging.info(f"Processing: {submission.title}")

            try:
                # Setup paths
                video_path = os.path.join(TEMP_DIR, f"{submission.id}_video.mp4")
                audio_path = os.path.join(TEMP_DIR, f"{submission.id}_audio.m4a")
                final_output_path = os.path.join(TEMP_DIR, f"{sanitized_title}.mp4")

                cookie_file_path = download_cookie_file(blob_service_client)

                # Download and combine streams
                download_reddit_stream(submission.url, video_path, 'bestvideo', cookie_file_path)

                # Check video duration
                try:
                    with VideoFileClip(video_path) as clip:
                        if clip.duration > 90:  # > 1 minute 30 seconds
                            logging.info(f"Skipping '{submission.title}' because video is longer than 1 minute 10 seconds ({clip.duration:.2f} seconds).")
                            # Add dummy mp4 file to the inbound blob container with the name of the video that is too long to prevent pipeline
                            dummy_file_path = os.path.join(TEMP_DIR, "dummy.mp4")
                            with open(dummy_file_path, "wb") as dummy_file:
                                dummy_file.write(b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42mp41')  # Minimal MP4 file header

                            upload_to_blob(inbound_container_client, dummy_file_path, blob_name)
                            logging.info(f"Uploaded dummy file for long video: {blob_name}")
                            continue
                except Exception as e:
                    logging.error(f"Could not check duration for video '{submission.title}': {e}")
                    continue

                download_reddit_stream(submission.url, audio_path, 'bestaudio', cookie_file_path)
                combine_audio_video(video_path, audio_path, final_output_path)

                # Upload final video
                upload_to_blob(inbound_container_client, final_output_path, blob_name)
                logging.info(f"Successfully uploaded: {blob_name}")

                processed_count += 1

            except Exception as e:
                logging.error(f"Error processing post '{submission.title}': {e}")

    except Exception as e:
        logging.error(f"Fatal error in RedditVideoScraper: {e}")
        raise

    finally:
        logging.info(f"Cleaning up temporary directory: {TEMP_DIR}")
        shutil.rmtree(TEMP_DIR, ignore_errors=True)