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
srt_blob_container_name = os.getenv('srtBlobStorage')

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
        if post.over_18 or post.score < 400:
            continue
        # Only accept livestream platform links
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com", "v.redd.it"]):
            # Check duration for v.redd.it videos
            if "v.redd.it" in post.url:
                try:
                    if post.media and 'reddit_video' in post.media:
                        duration = post.media['reddit_video'].get('duration', 0)
                        height = post.media['reddit_video'].get('height', 0)
                        width = post.media['reddit_video'].get('width', 0)
                        if (width, height) not in [(1280, 720), (1920, 1080)]:
                            logging.info(f"Skipping post: {post.title} (Resolution: {width}x{height} is not 720p or 1080p)")
                            continue
                        if duration > 90:
                            logging.info(f"Skipping post: {post.title} (Duration: {duration}s exceeds 90 seconds)")
                            continue
                except Exception as e:
                    logging.warning(f"Could not check duration for {post.title}: {e}")
                    continue
            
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

def vtt_to_srt(vtt_text: str) -> str:
    vtt_text = vtt_text.replace("\r\n", "\n").replace("\r", "\n")
    lines = vtt_text.split("\n")

    out = []
    cue_index = 1
    cue_lines = []
    in_cue = False

    def flush():
        nonlocal cue_index, cue_lines
        if cue_lines:
            out.append(str(cue_index))
            out.extend(cue_lines)
            out.append("")
            cue_index += 1
            cue_lines = []

    for line in lines:
        s = line.strip()

        # Skip header and notes
        if s == "WEBVTT" or s.startswith("NOTE"):
            continue

        if re.match(r"^\d\d:\d\d:\d\d\.\d\d\d\s-->\s\d\d:\d\d:\d\d\.\d\d\d", s):
            flush()
            in_cue = True
            cue_lines.append(s.replace(".", ","))
            continue

        if in_cue:
            if s == "":
                flush()
                in_cue = False
            else:
                cue_lines.append(line)

    flush()
    return "\n".join(out).strip() + "\n"

def download_srt(url, output_path):
    base = os.path.splitext(output_path)[0]
    temp_output = output_path + '.temp.mp4'
    
    try:
        logging.info(f"Starting download from URL: {url}")
        
        # Download video
        ydl_opts = {
            "skip_download": True,          # Get the subtitles only
            "outtmpl": base + ".%(ext)s",

            # Subtitles
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["en"],       # or ["all"]
            "subtitlesformat": "vtt",
            "quiet": True,
        }

        try:
            with YoutubeDL(ydl_opts) as ydl:
                ydl.download([url])
            logging.info(f"Download completed: {temp_output}")
        except Exception as e:
            logging.error(f"Failed to download video: {str(e)}")
            raise

        # Download the subtitle file
        vtt_files = glob.glob(base + ".*.vtt") + glob.glob(base + ".vtt")
        if vtt_files:
            # pick first; if you download multiple languages, loop them all
            for vtt_path in vtt_files:
                with open(vtt_path, "r", encoding="utf-8", errors="ignore") as f:
                    vtt_text = f.read()

                srt_text = vtt_to_srt(vtt_text)

                # Preserve lang code in filename if present
                # base.en.vtt -> base.en.srt
                srt_path = os.path.splitext(vtt_path)[0] + ".srt"
                with open(srt_path, "w", encoding="utf-8") as f:
                    f.write(srt_text)

                logging.info(f"Subtitles converted: {vtt_path} -> {srt_path}")
        else:
            logging.info("No VTT subtitles found to convert.")

    except Exception as e:
        logging.error(f"SRT generation failed: {str(e)}", exc_info=True)
        
        # Clean up temp file on error
        try:
            if os.path.exists(temp_output):
                os.remove(temp_output)
                logging.info(f"Cleaned up temporary file after error: {temp_output}")
        except Exception as cleanup_error:
            logging.warning(f"Failed to clean up temp file: {str(cleanup_error)}")
        
        return False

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
    srt_container_client = get_container_client(blob_service_client, srt_blob_container_name)
    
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
            

                video_file_path = os.path.join(temp_dir, f"video_{index}.mp4")
                srt_file_path = os.path.join(temp_dir, f"video_{index}.en.srt")
                
                # Download the video
                download_video(mirror_url, video_file_path)
                # Download the vtt file and convert to srt to store in tmp_dir, then upload to blob storage
                download_srt(mirror_url, srt_file_path)


                # Use the title of the post as the blob name
                sanitized_title = sanitize_title(post.title)
                blob_name = f"{sanitized_title}.mp4"
                already_processed_blob_name =f"{sanitized_title}.txt"

                # Upload the video to Azure Blob Storage
                upload_to_blob(inbound_container_client, video_file_path, blob_name)

                # Upload the srt file to the srt container
                srt_blob_name = f"{sanitized_title}.en.srt"
                upload_to_blob(srt_container_client, srt_file_path, srt_blob_name)

                # Upload the txt file to the alreadyprocessed container
                logging.info(f"Marking post as processed with blob: {already_processed_blob_name}")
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