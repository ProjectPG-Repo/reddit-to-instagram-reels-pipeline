# Standard library imports
import logging
import os
import re
import shutil
import tempfile
import time
import traceback
import uuid
from datetime import timedelta

# Third-party libraries
import moviepy.editor as mp
import numpy as np
import pysrt
from PIL import Image, ImageDraw, ImageFont

# Azure SDK imports
import azure.functions as func
from azure.cognitiveservices.speech import (
    SpeechConfig,
    AudioConfig,
    ResultReason,
    SpeechRecognizer,
)
from azure.storage.blob import BlobServiceClient


# Retrieve connection strings and container names
storage_connection_string = os.getenv('AzureWebJobsStorage')
outbound_container_name = os.getenv('outboundBlobStorage')

# Get values to use the Azure Speech Service
speech_key = os.getenv('AzureSpeechServiceKey')
speech_service_region = os.getenv('SpeechServiceRegion')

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

def transcribe_video_to_srt(video_path, speech_key, service_region, output_srt_path):
    subtitles = []  # Ensure subtitles list is defined here

    try:
        # Ensure the directory for the SRT file exists
        os.makedirs(os.path.dirname(output_srt_path), exist_ok=True)
        
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False, dir=os.path.dirname(output_srt_path)) as temp_audio:
            audio_path = temp_audio.name
        
        # Extract audio from the video
        video = mp.VideoFileClip(video_path)
        video.audio.write_audiofile(audio_path, codec='pcm_s16le')

        # Configure Azure Speech services
        speech_config = SpeechConfig(subscription=speech_key, region=service_region)
        audio_config = AudioConfig(filename=audio_path)
        speech_recognizer = SpeechRecognizer(speech_config=speech_config, audio_config=audio_config)

        def recognition_cb(evt):
            if evt.result.reason == ResultReason.RecognizedSpeech:
                start_time = evt.result.offset / 10_000_000
                duration = evt.result.duration / 10_000_000
                end_time = start_time + duration
                recognized_text = evt.result.text
                
                # Refine timing and segmentation
                split_segments = split_text_by_punctuation(recognized_text, start_time, end_time)
                subtitles.extend(split_segments)
            elif evt.result.reason == ResultReason.NoMatch:
                logging.info(f"No speech recognized: {evt.result.no_match_details}")

        speech_recognizer.recognized.connect(recognition_cb)
        speech_recognizer.start_continuous_recognition()

        # Explicit wait to ensure all recognition is complete
        time.sleep(video.duration + 2)
        speech_recognizer.stop_continuous_recognition()

        # Write subtitles to SRT file
        if subtitles:
            srt_content = [
                f"{i + 1}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n\n"
                for i, (text, start, end) in enumerate(subtitles)
            ]
            with open(output_srt_path, "w", encoding="utf-8") as srt_file:
                srt_file.writelines(srt_content)
            logging.info(f"Subtitle file saved to {output_srt_path}")
            
            # Verify the file exists and is not empty
            if os.path.exists(output_srt_path) and os.path.getsize(output_srt_path) > 0:
                logging.info(f"SRT file created successfully: {output_srt_path}")
                return True
            else:
                logging.error(f"SRT file is empty or not created: {output_srt_path}")
                return False
        else:
            logging.info("No subtitles collected.")
            return False

    except Exception as ex:
        logging.error(f"Transcription error: {ex}")
        logging.error(traceback.format_exc())
        return False

def resize_and_overlay_video(input_video_path, output_video_path, srt_path, font_size, text_color):
    def render_subtitle_image(text, video_size, initial_font_size, text_color):
        """Render subtitle text as an image with word wrapping and dynamic font adjustment."""
        max_width = video_size[0] - 60  # Allow some padding
        font_size = initial_font_size
        img_height = 150  # Adjust the image height for larger subtitles

        while True:
            font = ImageFont.load_default()
            draw = ImageDraw.Draw(Image.new("RGBA", (1, 1), (255, 255, 255, 0)))  # Dummy image to measure text
            lines = []
            current_line = ""

            # Word wrapping logic
            for word in text.split():
                test_line = f"{current_line} {word}".strip()
                width, _ = draw.textsize(test_line, font=font)
                if width <= max_width:
                    current_line = test_line
                else:
                    lines.append(current_line)
                    current_line = word

            if current_line:
                lines.append(current_line)

            wrapped_text = "\n".join(lines)
            _, total_height = draw.multiline_textsize(wrapped_text, font=font)

            # Adjust font size or exit the loop when it fits
            if total_height > img_height or font_size < 12:
                if font_size > 12:
                    font_size -= 2
                else:
                    break
            else:
                break

        img = Image.new("RGBA", (video_size[0], img_height), (255, 255, 255, 0))  # Transparent background
        draw = ImageDraw.Draw(img)
        text_width, text_height = draw.multiline_textsize(wrapped_text, font=font)
        position = ((video_size[0] - text_width) // 2, (img_height - text_height) // 2)  # Center the text
        draw.multiline_text(position, wrapped_text, font=font, fill=text_color)

        return np.array(img)
    
    """Resize a video to 9:16 aspect ratio with white background, and overlay subtitles."""
    logging.info(f"Starting video resize and overlay: {input_video_path}")
    try:
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False, dir=os.path.dirname(output_video_path)) as temp_audio:
            temp_audio_path = temp_audio.name

        # Load the subtitles from the SRT file
        subtitles = pysrt.open(srt_path)

        with mp.VideoFileClip(input_video_path) as video:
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
            background = mp.ColorClip(size=(new_width, new_height), color=(100, 65, 165), duration=video.duration)
            logging.info("Background clip created.")

            # Calculate position
            x_offset = (new_width - resized_video.size[0]) // 2
            y_offset = (new_height - resized_video.size[1]) // 2
            logging.info(f"Video position offsets: x_offset={x_offset}, y_offset={y_offset}")

            subtitle_clips = []
            for sub in subtitles:
                start = (sub.start.hours * 3600 + 
                         sub.start.minutes * 60 + 
                         sub.start.seconds + 
                         sub.start.milliseconds / 1000.0)
                end = (sub.end.hours * 3600 + 
                       sub.end.minutes * 60 + 
                       sub.end.seconds + 
                       sub.end.milliseconds / 1000.0)
                
                capitalized_text = sub.text.upper().replace(".", "")

                text_image = render_subtitle_image(capitalized_text, (new_width, 120), font_size, text_color)

                subtitle_y_position = y_offset + resized_video.size[1]

                text_clip = (mp.ImageClip(text_image, ismask=False)
                                 .set_start(start)
                                 .set_end(end)
                                 .set_position(("center", subtitle_y_position)))
                subtitle_clips.append(text_clip)

            final_video = mp.CompositeVideoClip([
                background,
                resized_video.set_position((x_offset, y_offset)),
                *subtitle_clips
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
    font_size = 48
    text_color = (255, 235, 59)

    # Generate a unique temporary directory for this execution
    temp_dir = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
    
    # Create subdirectories to ensure consistent paths
    inbound_dir = os.path.join(temp_dir, 'inbound')
    subtitles_dir = os.path.join(temp_dir, 'subtitles')
    os.makedirs(inbound_dir, exist_ok=True)
    os.makedirs(subtitles_dir, exist_ok=True)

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

        # Define paths for input and output files using the new subdirectories
        input_file_path = os.path.join(inbound_dir, input_blob_name)
        output_file_path = os.path.join(temp_dir, f'processed_{input_blob_name}')
        
        # Create SRT file path in the subtitles directory
        output_srt_path = os.path.join(subtitles_dir, f"subtitles_{os.path.splitext(input_blob_name)[0]}.srt")

        # Download blob with retries
        if not download_blob_with_retries(blob, input_file_path):
            logging.error("Blob download failed. Aborting processing.")
            return
        
        # Log all relevant paths for debugging
        logging.info(f"Temp Directory: {temp_dir}")
        logging.info(f"Input File Path: {input_file_path}")
        logging.info(f"Output File Path: {output_file_path}")
        logging.info(f"SRT Output Path: {output_srt_path}")

        # Start transcription
        logging.info(f"Starting transcription to create SRT file: {output_srt_path}")
        transcription_success = transcribe_video_to_srt(input_file_path, speech_key, speech_service_region, output_srt_path)

        # Only proceed if transcription was successful
        if transcription_success and os.path.exists(output_srt_path):
            # Process video
            logging.info(f"Processing video: {input_blob_name}")
            processed_video_path = resize_and_overlay_video(input_file_path, output_file_path, output_srt_path, font_size, text_color)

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
        else:
            logging.error(f"Transcription failed for: {input_blob_name}")

    except Exception as e:
        logging.error(f"Error during processing: {e}")
        logging.error(traceback.format_exc())

    finally:
        # Cleanup the temporary directory
        shutil.rmtree(temp_dir, ignore_errors=True)