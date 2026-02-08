import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
from yt_dlp import YoutubeDL
import re
from moviepy import VideoFileClip
import uuid
import glob

# Create a unique temporary directory for this invocation 
TEMP_DIR = tempfile.mkdtemp(prefix=f"reddit_scraper_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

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
                logging.info(f"Found already processed post: {post.title}")
                continue
            # Select this post
            video_posts.append(post)
            logging.info(f"Found post: {post.title} (Score: {post.score})")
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

def get_video_duration(url):
    """
    Get video duration in seconds without downloading the entire video.
    
    Args:
        url (str): URL of the video
        
    Returns:
        int or None: Duration in seconds, or None if unable to determine
    """
    try:
        ydl_opts = {
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 30,
        }
        with YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            return info.get('duration')
    except Exception as e:
        logging.warning(f"Could not get video duration for {url}: {e}")
        return None

def download_video(url, output_path):
    base = os.path.join(TEMP_DIR, f"dl_{uuid.uuid4().hex}")
    ydl_opts = {
        "format": "best",
        "outtmpl": base + ".%(ext)s",
        "http_headers": {"User-Agent": "Mozilla/5.0"},
    }

    with YoutubeDL(ydl_opts) as ydl:
        ydl.download([url])

    candidates = glob.glob(base + ".*")
    if not candidates:
        raise RuntimeError("yt-dlp produced no output file")
    downloaded_path = candidates[0]

    logging.info("Downloaded file: %s (%d bytes)", downloaded_path, os.path.getsize(downloaded_path))

    # IMPORTANT: force MoviePy temp audio into a writable folder
    temp_audio = os.path.join(TEMP_DIR, f"temp_audio_{uuid.uuid4().hex}.m4a")

    clip = None
    resized = None
    try:
        clip = VideoFileClip(downloaded_path)
        resized = clip.resized((1280, 720))
        resized.write_videofile(
            output_path,
            codec="libx264",
            audio_codec="aac",
            preset="veryfast",
            bitrate="2000k",
            audio_bitrate="96k",   
            audio_fps=48000,  
            fps=60,    
            temp_audiofile=temp_audio,   
            ffmpeg_params=["-pix_fmt", "yuv420p", "-b:a", "96k"],
        )
    finally:
        if resized:
            resized.close()
        if clip:
            clip.close()

        # cleanup
        if os.path.exists(downloaded_path):
            os.remove(downloaded_path)
        if os.path.exists(temp_audio):
            os.remove(temp_audio)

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
    
    # Only process the top 2 videos to avoid timeout
    posts_to_process = posts[:2]
    
    # Log which posts are being selected
    if len(posts_to_process) > 0:
        logging.info(f"Selected: {posts_to_process[0].title} (Score: {posts_to_process[0].score}) (Most upvotes)")
    if len(posts_to_process) > 1:
        logging.info(f"Selected: {posts_to_process[1].title} (Score: {posts_to_process[1].score}) (Runner-up)")
    
    results = []
    success_count = 0
    
    with tempfile.TemporaryDirectory() as temp_dir:
        for index, post in enumerate(posts_to_process):
            try:
                mirror_url = get_mirror_link(post)
                if not mirror_url:
                    logging.warning(f"No mirror found for post: {post.title}")
                    continue
                
                # Check video duration and skip if > 90 seconds
                duration = get_video_duration(mirror_url)
                logging.info(f"Video duration for '{post.title}': {duration} seconds")
                if duration and duration > 90:
                    logging.info(f"Skipping post due to duration: {post.title} ({duration} seconds)")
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