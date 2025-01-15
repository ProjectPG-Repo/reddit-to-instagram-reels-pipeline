import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
from yt_dlp import YoutubeDL
import re

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')

reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)

subreddit = reddit.subreddit('livestreamfail')

def find_video_posts(subreddit, desired_video_count=4):
    """
    Find video posts in the subreddit.
    
    Args:
        subreddit: The subreddit to search
        desired_video_count: How many video posts we want to find
        
    Returns:
        list: List of video posts found
    """
    video_posts = []
    for post in subreddit.top(limit=20, time_filter='day'):  # Increased limit to ensure we find enough video posts
        # ignore NSFW post
        if post.over_18:
            logging.info(f"Skipping NSFW post: {post.title}")
            continue
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com"]):
            video_posts.append(post)
            logging.info(f"Found a video post:")
            logging.info(f"Title: {post.title}")
            logging.info(f"URL: {post.url}")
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
    Download a video from various platforms (including mirror sites) using yt-dlp.
    """
    try:
        logging.info(f"Downloading video from {url}...")
        ydl_opts = {
            'outtmpl': output_path,
            'format': 'bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]',
            'merge_output_format': 'mp4',
            'postprocessors': [{
                'key': 'FFmpegVideoConvertor',
                'preferedformat': 'mp4',
            }],
            'http_headers': {
                'User-Agent': 'Mozilla/5.0'
            }
        }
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

def main(req: func.HttpRequest) -> func.HttpResponse:
    # Initialize Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return func.HttpResponse("Blob service initialization failed.", status_code=500)

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    
    # Find top 4 video posts
    posts = find_video_posts(subreddit, desired_video_count=4)
    if not posts:
        return func.HttpResponse("No video posts found.", status_code=404)
    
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

                # Upload the video to Azure Blob Storage
                upload_to_blob(inbound_container_client, video_file_path, blob_name)
                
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

    # Prepare response message
    response_message = f"Processed {len(posts)} posts. Successfully downloaded and uploaded {success_count} videos.\n\n"
    for result in results:
        response_message += f"Title: {result['title']}\n"
        response_message += f"URL: {result['url']}\n"
        response_message += f"Status: {result['status']}\n"
        if result['status'] == 'success':
            response_message += f"Blob Name: {result['blob_name']}\n"
        else:
            response_message += f"Error: {result['error']}\n"
        response_message += "\n"

    return func.HttpResponse(
        response_message,
        status_code=200 if success_count > 0 else 500
    )