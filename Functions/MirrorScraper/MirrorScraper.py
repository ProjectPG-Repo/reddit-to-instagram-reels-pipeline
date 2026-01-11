import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
from yt_dlp import YoutubeDL
import re
from datetime import datetime, timedelta, timezone

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
already_processed_container_name = os.getenv('alreadyprocessedBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

subreddit = reddit.subreddit('livestreamfail')

def find_video_posts(subreddit, desired_video_count, container_client):
    """
    Find video posts in the subreddit.
    Args:
        subreddit: The subreddit to search
        desired_video_count: How many video posts we want to find
        container_client: The already processed container (with .txt markers) used to check if a video was processed
    Returns:
        list: List of video posts found
    """
    # Track selected posts
    video_posts = []
    # Get list of existing blob filenames to avoid duplicates
    existing_blobs = [blob.name.split('/')[-1] for blob in container_client.list_blobs()]
    # Check the top posts of the day
    for post in subreddit.hot(limit=20):
        # Skip NSFW or low-upvote posts
        if post.over_18 or post.score < 200:
            continue
        # Only accept livestream platform links
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com", "v.redd.it"]):
            sanitized_title = sanitize_title(post.title)
            blob_name = f"{sanitized_title}.txt"
            # Skip if already uploaded
            if blob_name in existing_blobs:
                logging.info(f"Skipping already processed post: {post.title}")
                continue
            # Select this post
            video_posts.append(post)
            logging.info(f"Selected post: {post.title} (Score: {post.score})")
            # Stop if we've found enough
            if len(video_posts) >= desired_video_count:
                break
    return video_posts

def get_mirror_link(post):
    """
    Extract mirror link from the first pinned moderator comment.
    
    Args:
        post (praw.models.Submission): Reddit post to check
        
    Returns:
        str or None: Mirror link if found, None otherwise
    """
    try:
        post.comments.replace_more(limit=0)  # Load all top-level comments
        for comment in post.comments:
            # Check if comment is pinned and by moderator
            if comment.stickied and comment.distinguished == 'moderator':
                # Use regex to find arazu.io URLs
                urls = re.findall(r'https?://(?:www\.)?arazu\.io/[^\s\)\]]*', comment.body)
                if urls:
                    return urls[0]  # Return the first arazu.io URL found
    except Exception as e:
        logging.error(f"Error getting mirror link: {e}")
    return None

def download_video(url, output_path):
    """
    Download a video and ALWAYS output exactly 1280x720 mp4 (padded if needed).
    """
    try:
        logging.info(f"Downloading video from {url}...")

        # IMPORTANT:
        # yt-dlp treats outtmpl as a template; safest is to use %(ext)s and then rename if needed.
        # We'll output to output_path directly by using a temp template and forcing recode to mp4.
        outtmpl = os.path.splitext(output_path)[0] + ".%(ext)s"

        ydl_opts = {
            "outtmpl": outtmpl,

            # Download best quality, then we will normalize to 720p via ffmpeg recode.
            "format": "bestvideo+bestaudio/best",

            # Ensure we always end up with MP4 container
            "merge_output_format": "mp4",

            # THIS is the key: force an ffmpeg recode step even if source is already mp4
            # (equivalent to CLI: --recode-video mp4)
            "recodevideo": "mp4",

            # Make sure ffmpeg uses your scaling/padding rules + sane encode settings
            "postprocessor_args": [
                "-vf",
                "scale=1280:720:force_original_aspect_ratio=decrease,"
                "pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1",

                # Video encode (forces actual re-encode so geometry is guaranteed)
                "-c:v", "libx264",
                "-pix_fmt", "yuv420p",
                "-preset", "medium",
                "-crf", "18",
                "-profile:v", "high",
                "-level", "4.0",
                "-r", "30",

                # Audio encode
                "-c:a", "aac",
                "-b:a", "160k",
            ],

            "http_headers": {"User-Agent": "Mozilla/5.0"},
            "quiet": True,
            "noprogress": True,
        }

        with YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])

        # After download, yt-dlp will have produced "<base>.mp4" (because recodevideo=mp4).
        produced_path = os.path.splitext(output_path)[0] + ".mp4"

        # If caller passed something else (or just to be safe), ensure final path is exactly output_path.
        if produced_path != output_path:
            if os.path.exists(output_path):
                os.remove(output_path)
            os.rename(produced_path, output_path)

        logging.info(f"Video downloaded successfully as '{output_path}' (1280x720).")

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

def main(MirrorScraperTimer: func.TimerRequest) -> None:
    # Initialize Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    already_processed_container_client = get_container_client(blob_service_client, already_processed_container_name)
    
    # Return just the most popular video in the last x hours
    posts = find_video_posts(subreddit, desired_video_count=5, container_client=already_processed_container_client)
    if not posts:
        logging.warning("No video posts found.")
        return
    
    results = []
    success_count = 0
    
    with tempfile.TemporaryDirectory() as temp_dir:
        for index, post in enumerate(posts):
            try:
                mirror_url = get_mirror_link(post)
                if not mirror_url:
                    logging.warning(f"No mirror found for post: {post.title}")
                    continue

                video_file_path = os.path.join(temp_dir, f"video_{index}.mp4")
                
                # Download the video
                download_video(mirror_url, video_file_path)

                # Use the title of the post as the blob name
                sanitized_title = sanitize_title(post.title)
                blob_name = f"{sanitized_title}.mp4"
                already_processed_blob_name =f"{sanitized_title}.txt"

                # Upload the video to Azure Blob Storage
                upload_to_blob(inbound_container_client, video_file_path, blob_name)

                # Upload the txt file to the alreadyprocessed container
                already_processed_blob_client = already_processed_container_client.get_blob_client(already_processed_blob_name)
                already_processed_blob_client.upload_blob(b"", overwrite=True)
                
                success_count += 1
                results.append({
                    "title": post.title,
                    "url": post.url,
                    "blob_name": blob_name,
                    "status": "success"
                })

            except Exception as e:
                logging.error(f"Error processing post '{post.title}': {e}")
                results.append({
                    "title": post.title,
                    "url": post.url,
                    "status": "failed",
                    "error": str(e)
                })

    # Log results
    logging.info("Processed %d posts. Successfully downloaded and uploaded %d videos.", len(posts), success_count)
    for result in results:
        logging.info("Result: %s", result)