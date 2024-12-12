import os
import logging
from azure.storage.blob import BlobServiceClient
from moviepy.editor import VideoFileClip, CompositeVideoClip, ColorClip
import azure.functions as func

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
outbound_container_name = os.getenv('outboundBlobStorage')

# Set IMAGEIO_TEMP to make MoviePy/FFMPEG use /tmp for temp files
os.environ["IMAGEIO_TEMP"] = "/tmp"

def initialize_blob_service(connection_string):
    """Initialize the Blob Service Client."""
    if not connection_string:
        logging.error("Azure Blob Storage connection string is missing.")
        return None
    return BlobServiceClient.from_connection_string(connection_string)

def get_container_client(blob_service_client, container_name):
    """Get the container client."""
    return blob_service_client.get_container_client(container_name)

def list_blobs(container_client):
    """List all blobs in a container."""
    try:
        return list(container_client.list_blobs())
    except Exception as e:
        logging.error(f"Error listing blobs: {e}")
        raise e

def resize_and_overlay_video(input_video_path, output_video_path):
    try:
        with VideoFileClip(input_video_path) as video:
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
                ffmpeg_params=["-pix_fmt", "yuv420p"]
            )
        return output_video_path
    except Exception as e:
        logging.error(f"Error processing video: {e}")
        return None

def main(blob: func.InputStream):
    # Initialize the Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    # Get the inbound and outbound container clients
    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    outbound_container_client = get_container_client(blob_service_client, outbound_container_name)

    logging.info('Connected to containers')

