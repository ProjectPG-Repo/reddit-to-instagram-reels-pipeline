import logging
import azure.functions as func
import os
import praw
from azure.storage.blob import BlobServiceClient
import tempfile
import sys
import subprocess
from moviepy.editor import VideoFileClip, AudioFileClip


storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')


reddit = praw.Reddit(
    client_id=os.getenv('RedditClientId'),
    client_secret=os.getenv('RedditClientSecret'),
    user_agent=os.getenv('RedditUser')
)


def download_reddit_stream(post_url, output_path, stream_type):
    """
    Download video or audio stream separately.
    
    Args:
        post_url (str): Reddit post URL
        output_path (str): Where to save file
        stream_type (str): 'bestvideo' or 'bestaudio'
    """
    try:
        logging.info(f"Downloading {stream_type} from {post_url} to {output_path} ...")
        
        cmd = [
            sys.executable,
            '-m', 'yt-dlp',
            '-f', stream_type,
            '-o', output_path,
            post_url
        ]
        
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            logging.error(f"yt-dlp {stream_type} download failed: {result.stderr}")
            raise Exception(f"yt-dlp {stream_type} failed: {result.stderr}")
        logging.info(f"{stream_type} downloaded successfully as '{output_path}'")
    except Exception as e:
        logging.error(f"Failed to download {stream_type}: {e}")
        raise


def combine_audio_video(video_path, audio_path, output_path):
    """
    Combine separate video and audio files into a single MP4.
    
    Args:
        video_path (str): Path to video-only file.
        audio_path (str): Path to audio-only file.
        output_path (str): Path for the combined output file.
    """
    logging.info(f"Combining video '{video_path}' and audio '{audio_path}' into '{output_path}'")
    video_clip = VideoFileClip(video_path)
    audio_clip = AudioFileClip(audio_path)
    
    final_clip = video_clip.set_audio(audio_clip)
    final_clip.write_videofile(output_path, codec='libx264', audio_codec='aac')
    
    video_clip.close()
    audio_clip.close()
    final_clip.close()
    logging.info("Combining complete.")


def initialize_blob_service(connection_string):
    """
    Initialize the Azure Blob Service Client.
    
    Args:
        connection_string (str): Azure Storage connection string.
        
    Returns:
        BlobServiceClient: Initialized client or None if connection string missing.
    """
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)


def get_container_client(blob_service_client, container_name):
    """
    Get the container client for a specific container.
    
    Args:
        blob_service_client (BlobServiceClient): Initialized Blob Service Client.
        container_name (str): Name of the container.
        
    Returns:
        ContainerClient: Client for the specified container.
    """
    return blob_service_client.get_container_client(container_name)


def upload_to_blob(container_client, file_path, blob_name):
    """
    Upload a file to Azure Blob Storage.
    
    Args:
        container_client (ContainerClient): Blob container client.
        file_path (str): Local file path to upload.
        blob_name (str): Name for the blob in storage.
    """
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
    invalid_chars = '<>:"/\\|?*'
    for char in invalid_chars:
        title = title.replace(char, '')
    return title.strip()


def main(RedditVideoScraperTimer: func.TimerRequest) -> None:
    """
    Azure Function entry point triggered by timer.
    
    Downloads a Reddit video, merges audio and video if separate,
    and uploads the final video to Azure Blob Storage.
    """
    reddit_post_url = 'https://www.reddit.com/r/LivestreamFail/comments/1mcaaih/chess_streamer_tyler1_hosts_chess_esports_world/'
    
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    
    try:
        submission = reddit.submission(url=reddit_post_url)
        logging.info(f"Processing Reddit post: {submission.title} (ID: {submission.id})")
        
        sanitized_title = sanitize_title(submission.title)
        blob_name = f"{sanitized_title}.mp4"
        
        existing_blobs = [blob.name.split('/')[-1] for blob in inbound_container_client.list_blobs()]
        if blob_name in existing_blobs:
            logging.info(f"Video already processed: {submission.title}")
            return
        
        with tempfile.TemporaryDirectory() as temp_dir:
            video_path = os.path.join(temp_dir, f"{submission.id}_video.mp4")
            audio_path = os.path.join(temp_dir, f"{submission.id}_audio.m4a")
            output_path = os.path.join(temp_dir, f"{submission.id}_final.mp4")
            
            download_reddit_stream(reddit_post_url, video_path, 'bestvideo')
            download_reddit_stream(reddit_post_url, audio_path, 'bestaudio')
            
            combine_audio_video(video_path, audio_path, output_path)
            
            upload_to_blob(inbound_container_client, output_path, blob_name)
            
            logging.info(f"Successfully processed and uploaded: {submission.title}")
            
    except Exception as e:
        logging.error(f"Error processing Reddit video: {e}")
        raise