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

# Create a unique temporary directory for this invocation
TEMP_DIR = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

# Retrieve connection strings and container names
storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
outbound_container_name = os.getenv('outboundBlobStorage')

def calculate_timeout(video_duration):
    base_processing_time = 60  # 1 minute in seconds
    dynamic_multiplier = 4    # 4 seconds per second of video
    leeway_buffer = 120       # 2 minutes in seconds

    timeout_time = base_processing_time + (video_duration * dynamic_multiplier) + leeway_buffer
    return timeout_time

def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)

def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)

def resize_and_overlay_video(input_video_path, output_video_path):
    try:
        # Create a guaranteed writable temporary audio file
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False, dir=TEMP_DIR) as temp_audio:
            temp_audio_path = temp_audio.name

        with VideoFileClip(input_video_path) as video:
            video_duration = video.duration

            # Calculate new dimensions for 9:16 aspect ratio
            target_aspect = 9 / 16
            original_aspect = video.size[0] / video.size[1]

            if original_aspect > target_aspect:
                new_width = video.size[0]
                new_height = int(new_width / target_aspect)
            else:
                new_height = video.size[1]
                new_width = int(new_height * target_aspect)

            # Ensure dimensions are even
            new_width = new_width if new_width % 2 == 0 else new_width + 1
            new_height = new_height if new_height % 2 == 0 else new_height + 1

            resized_video = video.resize(newsize=(min(video.size[0], new_width), 
                                                 min(video.size[1], new_height)))

            # Create background
            background = ColorClip(size=(new_width, new_height), color=(100, 65, 165), duration=video.duration)

            # Calculate position
            x_offset = (new_width - resized_video.size[0]) // 2
            y_offset = (new_height - resized_video.size[1]) // 2

            final_video = CompositeVideoClip([
                background,
                resized_video.set_position((x_offset, y_offset))
            ])

            # Set audio
            final_video.audio = video.audio

            # Write final video
            final_video.write_videofile(
                output_video_path,
                remove_temp=True,
                audio_codec="aac",
                audio=True,
                threads=4,
                preset="ultrafast",
                ffmpeg_params=["-pix_fmt", "yuv420p"],
                temp_audiofile=temp_audio_path  # Use the guaranteed writable temp audio file
            )
            
        return output_video_path, video_duration
    except Exception as e:
        logging.error(f"Error processing video: {e}")
        logging.error(traceback.format_exc())
        return None, None
    
def main(blob: func.InputStream):
    # Initialize the Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    # Get the outbound container client
    outbound_container_client = get_container_client(blob_service_client, outbound_container_name)

    try:
        # Get the name of the uploaded blob
        input_blob_name = blob.name

        # Check if the uploaded file is an MP4
        if not input_blob_name.lower().endswith('.mp4'):
            logging.info(f"Skipping non-MP4 file: {input_blob_name}")
            return

        # Download the input blob to a temporary local file
        input_file_path = os.path.join(TEMP_DIR, input_blob_name)
        output_file_path = os.path.join(TEMP_DIR, f'processed_{input_blob_name}')

        # Ensure the directories exist
        os.makedirs(os.path.dirname(input_file_path), exist_ok=True)
        os.makedirs(os.path.dirname(output_file_path), exist_ok=True)

        # Download the blob from inbound container
        with open(input_file_path, 'wb') as input_file:
            input_file.write(blob.read())

        logging.info(f"Processing video: {input_blob_name}")
        logging.info(f"Input file path: {input_file_path}")
        logging.info(f"Output file path: {output_file_path}")

        # Verify input file exists and is readable
        if not os.path.exists(input_file_path):
            logging.error(f"Input file does not exist: {input_file_path}")
            return

        # Start timing the video processing
        start_time = time.time()

        # Process the video using resize_and_overlay_video function
        processed_video_path, video_duration = resize_and_overlay_video(input_file_path, output_file_path)

        # Calculate the expected processing timeout dynamically
        if video_duration:
            expected_time = calculate_timeout(video_duration)
        else:
            expected_time = 300  # Default to 5 minutes if video duration is unavailable

        # Check elapsed time
        elapsed_time = time.time() - start_time
        if elapsed_time > expected_time:
            raise TimeoutError(f"Video processing exceeded expected time of {expected_time} seconds.")

        if processed_video_path and os.path.exists(processed_video_path):
            # Upload the processed video to the outbound container
            with open(processed_video_path, 'rb') as output_file:
                outbound_container_client.upload_blob(
                    name=f'processed_{input_blob_name}', 
                    data=output_file
                )
            logging.info(f"Successfully processed and uploaded: processed_{input_blob_name}")
        else:
            logging.error(f"Failed to process video: {input_blob_name}")

    except TimeoutError as te:
        logging.warning(f"Retry triggered due to timeout: {te}")
        raise  # Re-raise the exception to trigger a retry

    except Exception as e:
        logging.error(f"Error processing blob {blob.name}: {e}")
        logging.error(traceback.format_exc())

    finally:
        # Clean up temporary files and directories
        try:
            shutil.rmtree(TEMP_DIR, ignore_errors=True)
        except Exception as cleanup_error:
            logging.error(f"Error cleaning up temporary directory {TEMP_DIR}: {cleanup_error}")