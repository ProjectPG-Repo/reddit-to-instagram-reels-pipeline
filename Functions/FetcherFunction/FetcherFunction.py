import os
import azure.functions as func
import logging
import praw
import requests
import re
from datetime import datetime
from azure.storage.blob import BlobServiceClient

# Sanitize filenames for blob names
def sanitize_filename(title, max_length=100):
    # Replace newlines and spaces with underscores, and remove invalid characters
    sanitized = re.sub(r'[<>:"/\\|?*\n]', '', title)
    return sanitized[:max_length]

# Define allowed image extensions
image_extensions = ['jpg', 'jpeg', 'png']

def initialize_reddit_client():
    client_id = os.getenv('RedditClientId')
    client_secret = os.getenv('RedditClientSecret')
    user_agent = os.getenv('RedditUser')

    if not client_id or not client_secret or not user_agent:
        logging.error("Reddit credentials are missing from environment variables.")
        return None

    return praw.Reddit(client_id=client_id, client_secret=client_secret, user_agent=user_agent)

def initialize_blob_service():
    connection_string = os.getenv('AzureWebJobsStorage')
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None

    return BlobServiceClient.from_connection_string(connection_string)

def download_image(media_url):
    try:
        response = requests.get(media_url)
        if response.status_code == 200:
            return response.content
        else:
            logging.warning(f"Failed to download media from URL: {media_url}")
            return None
    except Exception as e:
        logging.error(f"Error downloading image: {e}")
        return None

def upload_to_blob(container_client, blob_path, content):
    try:
        blob_client = container_client.get_blob_client(blob_path)
        blob_client.upload_blob(content, overwrite=True)
        logging.info(f"File saved to blob storage: {blob_path}")
    except Exception as e:
        logging.error(f"Error uploading to blob: {e}")

def process_post(post, index, today, container_client):
    if post.stickied:
        logging.info(f"Skipping pinned post: {post.title}")
        return

    # Sanitize the post title to create a valid blob name
    filename = sanitize_filename(post.title)
    
    # Media URL (image link)
    media_url = post.url
    if not media_url:
        logging.info(f"No media to download for post: {post.title}")
        return

    # Handle image posts by checking file extension
    file_extension = media_url.split(".")[-1].lower()
    if file_extension not in image_extensions:
        logging.info(f"Skipping non-image post: {post.title}")
        return

    # Create blob path for this post with the desired structure
    blob_path = f"({index}) - {today} /{filename}.{file_extension}"
    
    # Download the image file
    image_content = download_image(media_url)
    if image_content:
        upload_to_blob(container_client, blob_path, image_content)
    
def main(fetcherFunctionTimer: func.TimerRequest) -> None:
    logging.info('Timer trigger function ran at %s', datetime.utcnow().isoformat())

    # Initialize the Reddit client
    reddit = initialize_reddit_client()
    if reddit is None:
        logging.error("Reddit credentials not configured properly.")
        return

    # Initialize the Blob Service client
    blob_service_client = initialize_blob_service()
    if blob_service_client is None:
        logging.error("Azure Blob Storage not configured properly.")
        return

    # Get the container client for the 'inbound' container
    container_name = os.getenv('inboundBlobStorage')
    container_client = blob_service_client.get_container_client(container_name)

    # Get today's date
    today = datetime.now().strftime('%Y-%m-%d')

    # Get the subreddit name from environment variable
    subreddit_name = os.getenv('subredditName')

    try:
        # Get the top posts from the subreddit for the day
        subreddit = reddit.subreddit(subreddit_name)
        posts = list(subreddit.top(limit=int(os.getenv('numberOfPostToFetch')), time_filter='day'))
        posts.sort(key=lambda post: post.created_utc, reverse=True)  # Sort by creation time (descending order)

        # Process each post
        for index, post in enumerate(posts, start=1):
            process_post(post, index, today, container_client)

        logging.info(f"Top posts from r/{subreddit_name} have been processed and stored in blob storage.")

    except Exception as e:
        logging.error(f"Error while processing posts or storing to blob: {e}")
