import os
import logging
from azure.storage.blob import BlobServiceClient
from moviepy.editor import VideoFileClip, CompositeVideoClip, ColorClip
import azure.functions as func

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

def main(myblob: func.InputStream):
    logging.info(f"Blob trigger function processed blob \nName: {myblob.name}\nSize: {myblob.length} bytes")

    try:
        # Load storage connection string and container details
        storage_connection_string = os.getenv('AzureWebJobsStorage')
        inbound_container_name = os.getenv('inboundBlobStorage')

        # Check if blob is empty
        if myblob.length is None or myblob.length == 0:
            logging.error("Blob is empty.")
            return

        # Get blob details
        blob_service_client = BlobServiceClient.from_connection_string(storage_connection_string)

        # Download blob to temporary file
        local_input_path = f"/tmp/{os.path.basename(myblob.name)}"
        with open(local_input_path, "wb") as input_file:
            input_file.write(myblob.read())

        # Define output path
        local_output_path = f"/tmp/processed_{os.path.basename(myblob.name)}"

        # Process video
        result = resize_and_overlay_video(local_input_path, local_output_path)
        if result:
            logging.info(f"Video processed successfully: {result}")

            # Upload processed video back to blob storage
            processed_blob_name = f"processed/{os.path.basename(myblob.name)}"
            processed_blob_client = blob_service_client.get_blob_client(container=inbound_container_name, blob=processed_blob_name)

            with open(local_output_path, "rb") as output_file:
                processed_blob_client.upload_blob(output_file, overwrite=True)

            logging.info(f"Processed video uploaded to blob storage: {processed_blob_name}")
        else:
            logging.error("Video processing failed.")

    except Exception as e:
        logging.error(f"Unexpected error: {e}")

