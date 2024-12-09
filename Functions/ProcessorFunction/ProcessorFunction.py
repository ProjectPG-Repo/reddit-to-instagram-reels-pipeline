import logging
import azure.functions as func
import os
import random
from azure.storage.blob import BlobServiceClient
import moviepy.editor as mp
from moviepy.editor import VideoFileClip, AudioFileClip
import secrets

storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
outbound_container_name = os.getenv('outboundBlobStorage')
music_container_name = os.getenv('musicBlobStorage')  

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

def group_blobs_by_folder(blobs_list):
    """Group blobs by folder structure."""
    blob_folders = {}
    for blob in blobs_list:
        folder_name = '/'.join(blob.name.split('/')[:-1])
        if folder_name not in blob_folders:
            blob_folders[folder_name] = []
        blob_folders[folder_name].append(blob)
    return blob_folders

def download_blob(container_client, blob_name, local_path):
    """Download a blob to a local file."""
    try:
        blob_client = container_client.get_blob_client(blob_name)
        with open(local_path, "wb") as file:
            file.write(blob_client.download_blob().readall())
    except Exception as e:
        logging.error(f"Error downloading blob {blob_name}: {e}")
        raise e

def create_video_from_image(image_path, output_video_path):
    """Create a video from an image using moviepy."""
    try:
        clip = mp.ImageClip(image_path)
        # Calculate the new size while keeping the aspect ratio
        aspect_ratio = clip.w / clip.h
        target_width = 1080
        target_height = target_width / aspect_ratio
        
        # If height exceeds 1920, scale down
        if target_height > 1920:
            target_height = 1920
            target_width = target_height * aspect_ratio
        
        # Resize while maintaining aspect ratio, fit within 1080x1920
        clip = clip.resize((target_width, target_height)).on_color(size=(1080, 1920), color=(0, 0, 0), pos="center")
        
        # Set duration and add fade in/out effects
        clip = clip.set_duration(10)
        
        # Write the final video file
        clip.write_videofile(output_video_path, codec="libx264", fps=30, audio_codec="aac", ffmpeg_params=["-b:v", "2500k"])

    except Exception as e:
        print(f"An error occurred: {e}")
        
    except Exception as e:
        logging.error(f"Error creating video: {e}")
        raise e

def upload_blob(container_client, local_path, blob_name):
    """Upload a file to Blob Storage."""
    try:
        blob_client = container_client.get_blob_client(blob_name)
        with open(local_path, "rb") as file:
            blob_client.upload_blob(file, overwrite=True)
    except Exception as e:
        logging.error(f"Error uploading blob {blob_name}: {e}")
        raise e

def combine_video_with_audio(video_path, audio_path, output_path):
    """Combine video and audio into a single file."""
    try:
        video_clip = VideoFileClip(video_path)
        audio_clip = AudioFileClip(audio_path)

        # Adjust audio duration to match video duration
        if audio_clip.duration > video_clip.duration:
            audio_clip = audio_clip.subclip(0, video_clip.duration)
        else:
            audio_clip = audio_clip.set_duration(video_clip.duration)

        # Combine audio and video
        final_clip = video_clip.set_audio(audio_clip)

        # Save the final video with audio
        temp_audiofile_path = "/tmp/temp_audiofile.m4a"  # Temp audio file
        final_clip.write_videofile(output_path, codec="libx264", audio_codec="aac", temp_audiofile=temp_audiofile_path)

    except Exception as e:
        logging.error(f"Error combining video and audio: {e}")
        raise e

def delete_blob(container_client, image_blob_name):
    try:
        blob_client = container_client.get_blob_client(image_blob_name)
        blob_client.delete_blob()
        logging.info(f"Blob {image_blob_name} deleted successfully.")
    except Exception as e:
        logging.error(f"Failed to delete blob {image_blob_name}: {e}")

def main(processorFunctionTimer: func.TimerRequest) -> None:
    logging.info('Azure function triggered to process an image and generate a video with audio.')

    # Initialize the Blob Service Client
    blob_service_client = initialize_blob_service(storage_connection_string)
    if not blob_service_client:
        logging.error("Failed to initialize blob service.")
        return

    # Get the inbound and outbound container clients
    inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
    outbound_container_client = get_container_client(blob_service_client, outbound_container_name)
    music_container_client = get_container_client(blob_service_client, music_container_name)  # Music container client

    # List all blobs in the inbound container (for the image)
    try:
        blobs_list = list_blobs(inbound_container_client)
    except Exception as e:
        logging.error(f"Error listing blobs in the inbound container: {e}")
        return
    
    if not blobs_list:
        logging.info("No blobs found in the inbound container.")
        return

    # Group blobs by folder structure and select a random folder
    blob_folders = group_blobs_by_folder(blobs_list)
    if not blob_folders:
        logging.info("No folders found in the inbound container.")
        return

    selected_folder = random.choice(list(blob_folders.keys()))
    
    # Filter out non-image files
    image_blobs = [blob for blob in blob_folders[selected_folder] if blob.name.lower().endswith((".jpeg", ".jpg", ".png"))]

    # Ensure exactly one image file is present
    if len(image_blobs) != 1:
        logging.error(f"Expected exactly one image in the folder '{selected_folder}', but found {len(image_blobs)}.")
        return

    image_blob = image_blobs[0]

    # Download the image file from blob storage
    try:
        image_local_path = f"/tmp/{os.path.basename(image_blob.name)}"
        download_blob(inbound_container_client, image_blob.name, image_local_path)
    except Exception as e:
        logging.error(f"Error downloading image: {e}")
        return

    # Select an audio file from the music container
    try:
        music_blobs = list_blobs(music_container_client)
        audio_blobs = [blob for blob in music_blobs if blob.name.lower().endswith((".mp3", ".wav"))]
        if not audio_blobs:
            logging.error("No audio files found in the music container.")
            return
        
        # Seed random
        random.seed(secrets.randbits(32))

        # Pick a random audio file
        audio_blob = random.choice(audio_blobs)
        audio_local_path = f"/tmp/{os.path.basename(audio_blob.name)}"
        download_blob(music_container_client, audio_blob.name, audio_local_path)
    except Exception as e:
        logging.error(f"Error downloading audio: {e}")
        return

    # Create a video from the image
    output_video_name = f"{os.path.splitext(os.path.basename(image_blob.name))[0]}.mp4"
    output_video_path = f"/tmp/{output_video_name}"

    try:
        create_video_from_image(image_local_path, output_video_path)
    except Exception as e:
        logging.error(f"Error creating video: {e}")
        return

    # Combine the generated video with the audio
    output_final_video_path = f"/tmp/final_{output_video_name}"

    try:
        combine_video_with_audio(output_video_path, audio_local_path, output_final_video_path)
    except Exception as e:
        logging.error(f"Error combining video with audio: {e}")
        return

    # Upload the generated video with audio to the outbound container inside the parent folder
    try:
        upload_blob(outbound_container_client, output_final_video_path, f"{output_video_name}")
    except Exception as e:
        logging.error(f"Error uploading video to outbound storage: {e}")
        return

    # Call the blob deletion function
    delete_blob(inbound_container_client, image_blob.name)

    logging.info(f"Video with audio {output_video_name} created and uploaded successfully from the folder '{selected_folder}' to outbound.")
