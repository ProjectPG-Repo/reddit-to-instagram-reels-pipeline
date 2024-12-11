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

def main(blob: func.InputStream):
    logging.info(f"Python Blob trigger function processed blob\n"
                 f"Name: {blob.name}\n"
                 f"Blob Size: {blob.length} bytes")

    try:
        blob_content = blob.read().decode('utf-8')
        logging.info(f"Blob content: {blob_content}")
    except Exception as e:
        logging.error(f"An error occurred while processing the blob: {str(e)}")

