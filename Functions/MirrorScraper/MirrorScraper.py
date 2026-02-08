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
import struct
from typing import Optional, Tuple
import requests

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

# -------- MP4 Duration Extraction Helper Functions --------
def _u32(b: bytes) -> int:
    return struct.unpack(">I", b)[0]


def _u64(b: bytes) -> int:
    return struct.unpack(">Q", b)[0]


def _iter_atoms(buf: bytes, start: int = 0, end: Optional[int] = None):
    """
    Yields (atom_type, atom_start, atom_size, header_size, atom_payload_start, atom_payload_end)
    over a bytes buffer.
    """
    if end is None:
        end = len(buf)
    i = start
    while i + 8 <= end:
        size = _u32(buf[i : i + 4])
        atype = buf[i + 4 : i + 8].decode("latin-1", errors="replace")
        header = 8
        if size == 1:
            # extended 64-bit size
            if i + 16 > end:
                break
            size = _u64(buf[i + 8 : i + 16])
            header = 16
        elif size == 0:
            # extends to end of file (we only have a buffer; extend to end of buffer)
            size = end - i

        atom_start = i
        atom_end = i + size
        if atom_end > end:
            # Incomplete atom in this buffer
            break

        payload_start = i + header
        payload_end = atom_end
        yield atype, atom_start, size, header, payload_start, payload_end
        i = atom_end


def _find_moov_and_mvhd(buf: bytes) -> Optional[Tuple[int, int]]:
    """
    Find mvhd atom within moov in the provided buffer.
    Returns (mvhd_payload_start, mvhd_payload_end) or None
    """
    for atype, astart, asize, header, pstart, pend in _iter_atoms(buf):
        if atype == "moov":
            # moov is a container; search inside it
            for t2, s2, sz2, h2, ps2, pe2 in _iter_atoms(buf, start=pstart, end=pend):
                if t2 == "mvhd":
                    return ps2, pe2
    return None


def _parse_mvhd_duration_seconds(mvhd_payload: bytes) -> Optional[float]:
    """
    Parse mvhd payload bytes and return duration in seconds.
    mvhd payload starts immediately after atom header (size+type[+ext]).
    """
    if len(mvhd_payload) < 20:
        return None

    version = mvhd_payload[0]
    # flags = mvhd_payload[1:4]  # unused
    if version == 0:
        # creation(4) modification(4) timescale(4) duration(4)
        if len(mvhd_payload) < 4 + 4 + 4 + 4 + 4:
            return None
        timescale = _u32(mvhd_payload[12:16])
        duration = _u32(mvhd_payload[16:20])
    elif version == 1:
        # creation(8) modification(8) timescale(4) duration(8)
        if len(mvhd_payload) < 4 + 8 + 8 + 4 + 8:
            return None
        timescale = _u32(mvhd_payload[20:24])
        duration = _u64(mvhd_payload[24:32])
    else:
        return None

    if timescale == 0:
        return None
    return duration / timescale


def _http_range_get(url: str, start: int, end_inclusive: int, timeout: int = 20) -> bytes:
    headers = {"Range": f"bytes={start}-{end_inclusive}"}
    r = requests.get(url, headers=headers, timeout=timeout)
    # 206 Partial Content is ideal, but some servers might still return 200
    r.raise_for_status()
    return r.content


def resolve_media_url(url: str) -> Tuple[str, Optional[str]]:
    """
    Resolve the input page/link to a direct media URL (usually mp4/m3u8) using yt-dlp.
    No subprocess, no download.
    Returns: (media_url, ext_guess)
    """
    ydl_opts = {
        "quiet": True,
        "skip_download": True,
        "noplaylist": True,
    }
    with YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=False)

    # Some extractors put the direct URL at top-level
    if isinstance(info, dict) and info.get("url"):
        return info["url"], info.get("ext")

    # Otherwise choose a "best" format url
    formats = (info or {}).get("formats") or []
    formats = [f for f in formats if isinstance(f, dict) and f.get("url")]

    if not formats:
        raise RuntimeError("yt-dlp did not return a direct media URL")

    # Prefer video (vcodec != none), then highest bitrate
    formats.sort(
        key=lambda f: (
            f.get("vcodec") != "none",
            f.get("tbr") or 0,
            f.get("filesize") or 0,
        ),
        reverse=True,
    )
    best = formats[0]
    return best["url"], best.get("ext")


def mp4_duration_seconds(url: str, max_probe_mb: int = 24) -> Optional[int]:
    """
    Try to compute MP4 duration by reading only parts of the file (Range requests).
    Falls back to streaming the beginning if Range is unsupported.

    max_probe_mb: maximum total probe budget for streaming fallback.
    """
    # 1) Try head chunks to catch "fast start" MP4s (moov at beginning)
    head_sizes = [256 * 1024, 1024 * 1024, 2 * 1024 * 1024, 4 * 1024 * 1024]  # up to 4MB
    for sz in head_sizes:
        try:
            buf = _http_range_get(url, 0, sz - 1)
            loc = _find_moov_and_mvhd(buf)
            if loc:
                ps, pe = loc
                sec = _parse_mvhd_duration_seconds(buf[ps:pe])
                if sec is not None:
                    return int(round(sec))
        except requests.RequestException:
            break  # try other approaches

    # 2) Try tail chunks (moov often at the end if not optimized)
    tail_sizes = [2 * 1024 * 1024, 6 * 1024 * 1024, 12 * 1024 * 1024]  # up to 12MB from end
    # Need content length
    try:
        h = requests.head(url, timeout=15, allow_redirects=True)
        h.raise_for_status()
        clen = h.headers.get("Content-Length")
        total = int(clen) if clen and clen.isdigit() else None
    except requests.RequestException:
        total = None

    if total:
        for sz in tail_sizes:
            start = max(0, total - sz)
            try:
                buf = _http_range_get(url, start, total - 1)
                loc = _find_moov_and_mvhd(buf)
                if loc:
                    ps, pe = loc
                    sec = _parse_mvhd_duration_seconds(buf[ps:pe])
                    if sec is not None:
                        return int(round(sec))
            except requests.RequestException:
                # ignore and keep trying
                pass

    # 3) Streaming fallback: read the start of the file progressively until moov/mvhd appears
    # (Some servers ignore Range. This reads at most max_probe_mb.)
    try:
        with requests.get(url, stream=True, timeout=20) as r:
            r.raise_for_status()
            buf = bytearray()
            limit = max_probe_mb * 1024 * 1024
            for chunk in r.iter_content(chunk_size=256 * 1024):
                if not chunk:
                    continue
                buf.extend(chunk)
                if len(buf) > limit:
                    break
                loc = _find_moov_and_mvhd(buf)
                if loc:
                    ps, pe = loc
                    sec = _parse_mvhd_duration_seconds(bytes(buf[ps:pe]))
                    if sec is not None:
                        return int(round(sec))
    except requests.RequestException:
        pass

    return None


def get_video_duration(url):
    """
    Get video duration in seconds without downloading the entire video.
    Uses efficient MP4 metadata extraction via Range requests.
    
    Args:
        url (str): URL of the video or page containing the video
        
    Returns:
        int or None: Duration in seconds, or None if unable to determine
    """
    try:
        # Resolve page/link to direct media URL
        media_url, ext = resolve_media_url(url)
        logging.info(f"Resolved media URL (ext={ext}): {media_url}")

        # Extract duration from MP4 metadata
        dur = mp4_duration_seconds(media_url)
        if dur is None:
            logging.warning("Could not extract duration from MP4 metadata (moov/mvhd not found in probe window).")
            return None

        logging.info(f"Duration (seconds): {dur}")
        return dur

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