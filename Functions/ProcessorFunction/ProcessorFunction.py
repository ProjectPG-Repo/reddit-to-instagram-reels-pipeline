import os
import logging
import tempfile
import shutil
import traceback
import time
import azure.functions as func
from azure.storage.blob import BlobServiceClient
from moviepy.editor import VideoFileClip, CompositeVideoClip, ColorClip
import uuid
from datetime import timedelta
import re

# Create a unique temporary directory for this invocation
TEMP_DIR = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

# Retrieve connection strings and container names
storage_connection_string = os.getenv('AzureWebJobsStorage')
outbound_container_name = os.getenv('outboundBlobStorage')

# Get values to use the Azure Speech Service
speech_key = os.getenv('AzureSpeechServiceKey')
speech_service_region = os.getenv('SpeechServiceRegion')


# Transcription functions
def format_timestamp(seconds):
    td = timedelta(seconds=seconds)
    total_seconds = int(td.total_seconds())
    milliseconds = int((td.total_seconds() - total_seconds) * 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

def split_text_by_punctuation(text, start_time, end_time):
    segments = re.split(r'(?<=[.!?])\s+', text)
    total_duration = end_time - start_time
    segment_durations = []

    # Calculate duration for each segment proportional to its length
    total_chars = sum(len(segment) for segment in segments)
    for segment in segments:
        proportion = len(segment) / total_chars if total_chars > 0 else 1 / len(segments)
        segment_durations.append(total_duration * proportion)

    result = []
    current_start_time = start_time
    
    for segment, duration in zip(segments, segment_durations):
        clean_segment = segment.strip()
        current_end_time = current_start_time + duration
        result.append((clean_segment, current_start_time, current_end_time))
        current_start_time = current_end_time
    
    return result

def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)

def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)

def download_blob_with_retries(blob, file_path, retries=3, delay=5):
    """Download blob with retry logic."""
    attempt = 0
    while attempt < retries:
        try:
            with open(file_path, 'wb') as file:
                file.write(blob.read())
            logging.info("Blob downloaded successfully.")
            return True
        except Exception as e:
            attempt += 1
            logging.warning(f"Attempt {attempt} to download blob failed: {e}")
            if attempt < retries:
                logging.info(f"Retrying download in {delay} seconds...")
                time.sleep(delay)
            else:
                logging.error("Failed to download blob after all retries.")
    return False

def resize_and_overlay_video(input_video_path, output_video_path):
    logging.info(f"Starting video resize and overlay: {input_video_path}")
    try:
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False, dir=TEMP_DIR) as temp_audio:
            temp_audio_path = temp_audio.name

        with VideoFileClip(input_video_path) as video:

            logging.info(f"Original video dimensions: {video.size}")

            # Calculate new dimensions for 9:16 aspect ratio
            target_aspect = 9 / 16
            original_aspect = video.size[0] / video.size[1]

            if original_aspect > target_aspect:
                new_width = video.size[0]
                new_height = int(new_width / target_aspect)
            else:
                new_height = video.size[1]
                new_width = int(new_height * target_aspect)

            logging.info(f"Calculated dimensions: new_width={new_width}, new_height={new_height}")

            # Ensure dimensions are even
            new_width = new_width if new_width % 2 == 0 else new_width + 1
            new_height = new_height if new_height % 2 == 0 else new_height + 1

            logging.info(f"Adjusted dimensions for even values: new_width={new_width}, new_height={new_height}")

            resized_video = video.resize(newsize=(min(video.size[0], new_width), 
                                                 min(video.size[1], new_height)))

            logging.info(f"Resized video dimensions: {resized_video.size}")

            # Create background
            background = ColorClip(size=(new_width, new_height), color=(100, 65, 165), duration=video.duration)
            logging.info("Background clip created.")

            # Calculate position
            x_offset = (new_width - resized_video.size[0]) // 2
            y_offset = (new_height - resized_video.size[1]) // 2
            logging.info(f"Video position offsets: x_offset={x_offset}, y_offset={y_offset}")

            final_video = CompositeVideoClip([
                background,
                resized_video.set_position((x_offset, y_offset))
            ])

            # Set audio
            final_video.audio = video.audio

            # Write final video
            logging.info(f"Writing final video to: {output_video_path}")
            final_video.write_videofile(
                output_video_path,
                remove_temp=True,
                audio_codec="aac",
                audio=True,
                threads=0,
                preset="ultrafast",
                ffmpeg_params=["-pix_fmt", "yuv420p"],
                temp_audiofile=temp_audio_path  # Use the guaranteed writable temp audio file
            )

        logging.info(f"Video processing complete: {output_video_path}")
        return output_video_path
    except Exception as e:
        logging.error(f"Error processing video: {e}")
        logging.error(traceback.format_exc())
        return None

def main(blob: func.InputStream):
    # Generate a unique temporary directory for this execution
    temp_dir = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")

    logging.info(f"{speech_key}")
    logging.info(f"{speech_service_region}")

    try:
        # Initialize Blob Service Client
        blob_service_client = initialize_blob_service(storage_connection_string)
        if not blob_service_client:
            logging.error("Failed to initialize blob service.")
            return

        outbound_container_client = get_container_client(blob_service_client, outbound_container_name)

        # Get the name of the uploaded blob
        input_blob_name = blob.name
        if not input_blob_name.lower().endswith('.mp4'):
            logging.info(f"Skipping non-MP4 file: {input_blob_name}")
            return

        # Define paths for input and output files
        input_file_path = os.path.join(temp_dir, input_blob_name)
        output_file_path = os.path.join(temp_dir, f'processed_{input_blob_name}')

        # Ensure the directories exist
        os.makedirs(os.path.dirname(input_file_path), exist_ok=True)
        os.makedirs(os.path.dirname(output_file_path), exist_ok=True)

        # Download blob with retries
        if not download_blob_with_retries(blob, input_file_path):
            logging.error("Blob download failed. Aborting processing.")
            return

        # Process video
        logging.info(f"Processing video: {input_blob_name}")
        processed_video_path = resize_and_overlay_video(input_file_path, output_file_path)

        if processed_video_path and os.path.exists(processed_video_path):
            # Upload the processed video to the outbound container
            with open(processed_video_path, 'rb') as output_file:
                outbound_container_client.upload_blob(
                    name=f'{os.path.basename(blob.name)}', 
                    data=output_file
                )
            logging.info(f"Successfully processed and uploaded: processed_{input_blob_name}")
        else:
            logging.error(f"Failed to process video: {input_blob_name}")

    except Exception as e:
        logging.error(f"Error during processing: {e}")
        logging.error(traceback.format_exc())

    finally:
        # Cleanup the temporary directory
        shutil.rmtree(temp_dir, ignore_errors=True)