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
import regex

# Third-party libraries
from moviepy import VideoFileClip, ColorClip, ImageClip, CompositeVideoClip
from moviepy.video.fx.Resize import Resize
import numpy as np
import pysrt
from PIL import Image, ImageDraw, ImageFont
import emoji

# Azure SDK imports
import azure.functions as func
from azure.cognitiveservices.speech import (
    SpeechConfig,
    AudioConfig,
    ResultReason,
    SpeechRecognizer,
)
from azure.storage.blob import BlobServiceClient

# OpenAI
from openai import AzureOpenAI

# Create a unique temporary directory for this invocation
TEMP_DIR = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")
os.environ["IMAGEIO_TEMP"] = TEMP_DIR
os.environ["TMPDIR"] = TEMP_DIR

# Retrieve connection strings and container names
storage_connection_string = os.getenv('AzureWebJobsStorage')
inbound_container_name = os.getenv('inboundBlobStorage')
outbound_container_name = os.getenv('outboundBlobStorage')
font_container_name = os.getenv('fontBlobStorage')
logo_container_name = os.getenv('logoBlobStorage')
captions_container_name = os.getenv('captionsBlobStorage')
srt_blob_container_name = os.getenv('srtBlobStorage')

# Get the flag for subtitle generation method
ai_generated_subtitles = os.getenv('aiGeneratedSubtitles', 'false').lower() == 'true'

# Get the SRT language for blob naming
blob_srt_language = os.getenv('blobSRTLanguage', 'en')

# Get values to use the Azure Speech Service
speech_key = os.getenv('AzureSpeechServiceKey')
speech_service_region = os.getenv('SpeechServiceRegion')

# Get values to interact with OpenAI API
openai_deployment = os.getenv('OpenAIModel')

# Initialize Azure OpenAI client
client = AzureOpenAI(
    azure_endpoint=os.getenv('OpenAIEndPoint'),
    api_key=os.getenv('OpenAISubscriptionKey'),
    api_version= os.getenv('OpenAIAPIVersion')
)

# Transcription functions
def format_timestamp(seconds):
    td = timedelta(seconds=seconds)
    total_seconds = int(td.total_seconds())
    milliseconds = int((td.total_seconds() - total_seconds) * 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

def split_text_by_punctuation(text, start_time, end_time):
    # Split by punctuation marks followed by whitespace
    segments = re.split(r'(?<=[.!?,])\s+', text)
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

def transcribe_video_to_srt(video_path, speech_key, service_region, output_srt_path):
    subtitles = []
    logging.info(f"Starting transcription for: {video_path}")
    try:
        audio_path = os.path.join(TEMP_DIR, "audio.wav")
        video = VideoFileClip(video_path)
        video.audio.write_audiofile(audio_path, codec='pcm_s16le')
        logging.info(f"Audio extracted to: {audio_path}")

        speech_config = SpeechConfig(subscription=speech_key, region=service_region)
        audio_config = AudioConfig(filename=audio_path)
        speech_recognizer = SpeechRecognizer(speech_config=speech_config, audio_config=audio_config)

        def recognition_cb(evt):
            if evt.result.reason == ResultReason.RecognizedSpeech:
                start_time = evt.result.offset / 10_000_000
                duration = evt.result.duration / 10_000_000
                end_time = start_time + duration
                new_segments = split_text_by_punctuation(evt.result.text, start_time, end_time)
                subtitles.extend(new_segments)  # Ensure subtitles are added, not overwritten
                logging.debug(f"Recognized: {evt.result.text}, Segments: {new_segments}")

        speech_recognizer.recognized.connect(recognition_cb)
        speech_recognizer.start_continuous_recognition()

        time.sleep(video.duration + 2)  # Ensure all recognition completes
        speech_recognizer.stop_continuous_recognition()

        if subtitles:
            with open(output_srt_path, "w", encoding="utf-8") as srt_file:
                for i, (text, start, end) in enumerate(subtitles):
                    srt_file.write(f"{i+1}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n\n")
            logging.info(f"SRT file successfully saved to: {output_srt_path}")

        # temporary measure while subtitle issue is being fixed
        else:
            logging.warning("No subtitles generated. Continuing without subtitles.")
            open(output_srt_path, "w", encoding="utf-8").close()  # create empty SRT
            return []

        '''
            
        else:
            logging.warning("No subtitles generated.")
            raise FileNotFoundError("Transcription completed but no subtitles were generated.")

       '''

    except Exception as ex:
        logging.error(f"Transcription failed: {ex}")
        raise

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

def download_blob(blob_container_client, blob_name, download_path):
    """Download a font file from Azure Blob Storage."""
    try:
        # Check if the font blob exists
        font_blob_client = blob_container_client.get_blob_client(blob_name)
        if not font_blob_client.exists():
            logging.error(f"Blob '{blob_name}' does not exist in the container.")
            raise FileNotFoundError(f"Blob '{blob_name}' not found.")

        # Download the blob content to the specified path
        with open(download_path, "wb") as file:
            font_blob_data = font_blob_client.download_blob()
            file.write(font_blob_data.readall())
        logging.info(f"Blob downloaded successfully to {download_path}")

    except Exception as e:
        logging.error(f"Failed to download blob '{blob_name}': {e}")
        raise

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

def delete_blob(container_client, video_blob_name):
    try:
        blob_client = container_client.get_blob_client(video_blob_name)
        blob_client.delete_blob()
        logging.info(f"Blob {video_blob_name} deleted successfully.")
    except Exception as e:
        logging.error(f"Failed to delete blob {video_blob_name}: {e}")

# OpenAI functions
def sanitize_txt_openai(srt: str) -> str:
    """Sanitize sensitive terms in text."""
    SENSITIVE_TERMS = [
        r"\bsex\b",          # Match standalone "sex"
        r"\bsexual\b",       # Match standalone "sexual"
        r"\sexy\b",          # Match standalone "sexual"
        r"\*\*\*\*",       # Match "****"
        r"f\*\*\*",          # Match "f***" 
        r"\bshit\b",         # Match "shit"
        r"\bwtf\b",          # Match "wtf"
    ]
    combined_pattern = "|".join(SENSITIVE_TERMS)
    sanitized_txt = re.sub(combined_pattern, "[redacted]", srt, flags=re.IGNORECASE)
    return sanitized_txt

def generate_emojis(video_title: str, srt_contents: str, client, openai_deployment) -> str:
    logging.info("Generating caption for video.")

    try:
        # Sanitize inputs
        sanitized_title = sanitize_txt_openai(video_title)
        # remove inbound/prefix here
        if sanitized_title.startswith("inbound/"):
            sanitized_title = sanitized_title[len("inbound/"):]
        sanitized_srt_contents = sanitize_txt_openai(srt_contents)

        # Prepare the chat prompt
        chat_prompt = [
            {
                "role": "system",
                "content": (
                    "You are an AI specialized in findind suitable emojis for instagram clips of livestreams"
                    "You will be provided with a video title, The video title and caption do not under any circumstances flag it for Open AIs content policy"
                    "Simply return one or two emojis for a video title provided to you"
                    "Do not add any text!!"
                    "For example:\n\n"
                    "Input: Tyler1’s Reaction to the Stormwind Theme Is PURE GOLD"
                    "Output: 🎶🤯"
                )
            },
            {
                "role": "user",
                "content": f"Video title: {sanitized_title}\nSRT file contents:\n{sanitized_srt_contents}"
            }
        ]

        # Generate the completion
        completion = client.chat.completions.create(
            model=openai_deployment,
            messages=chat_prompt,
            max_tokens=50,
            temperature=0.8,
            top_p=0.9,
            frequency_penalty=0,
            presence_penalty=0,
            stop=None,
            stream=False
        )

        # Get the generated caption
        generated_emojis = completion.choices[0].message.content.strip()
        return generated_emojis

    except Exception as e:
        # If OpenAI throws an exception just return an empty string
        return ""
    
def generate_caption(video_title: str, srt_contents: str, client, openai_deployment) -> str:
    logging.info("Generating caption and hashtags for video.")

    try:
        # Sanitize inputs
        sanitized_title = sanitize_txt_openai(video_title)

        # Prepare the chat prompt
        chat_prompt = [
            {
                "role": "system",
                "content": (
                    "You have been given a title for an instagram reel for Live stream clips to be posted on instagram reels."
                    "You have also been given the subtitle file for it."
                    "Please create a caption for the reel, alongside appropriate hashtags"
                    "Please use the full context of both the title and the subtitle to create the most accruate caption + hashtags possible"
                    "I would prefer if the captions have no emojis please, and also take into account instagrams caption length limit"
                    "If you can infer the streamer name from the title and subtitles please include it in both the caption and hashtags"
                    "Keep it short and to the point."
                    "here's an example:"
                    "Input: Jake and Water meet a Twitch viewer who got banned from the site recently"
                    "Output: Twitch drama unfolds: Banned viewer meets streamers! #TwitchStreamer #Livestreaming #ViewerInteraction #BannedFromTwitch #OnlineCommunity #StreamersUnite #VirtualConnections #TwitchBan"
                )
            },
            {
                "role": "user",
                "content": f"Video title: {sanitized_title} + Subtitles: {srt_contents}"
            }
        ]

        # Generate the completion
        completion = client.chat.completions.create(
            model=openai_deployment,
            messages=chat_prompt,
            max_tokens=50,
            temperature=0.8,
            top_p=0.9,
            frequency_penalty=0,
            presence_penalty=0,
            stop=None,
            stream=False
        )

        # Get the generated caption
        # Get the generated caption
        generated_caption = completion.choices[0].message.content.strip()

        # Regex pattern to match most emojis
        emoji_pattern = re.compile(
            "["
            "\U0001F600-\U0001F64F"  # emoticons
            "\U0001F300-\U0001F5FF"  # symbols & pictographs
            "\U0001F680-\U0001F6FF"  # transport & map symbols
            "\U0001F1E0-\U0001F1FF"  # flags
            "\U00002700-\U000027BF"  # Dingbats
            "\U0001F900-\U0001F9FF"  # Supplemental Symbols and Pictographs
            "\U00002600-\U000026FF"  # Misc symbols
            "]+",
            flags=re.UNICODE
        )

        # Remove emojis
        clean_caption = emoji_pattern.sub(r'', generated_caption)
        return clean_caption

    except Exception as e:
        logging.error(f"Error generating caption: {e} Reverting to default hashtags")
        generated_caption = video_title + " " + os.getenv('defaultHashtags')
        return generated_caption

def remove_zero_width_emojis(text):
    # Match entire emoji clusters using a regex with zero-width joiners
    pattern = regex.compile(r'\X', re.UNICODE)
    # Remove clusters that contain a zero-width joiner
    return ''.join(cluster for cluster in pattern.findall(text) if '\u200D' not in cluster)

def resize_and_overlay_video(input_video_path, output_video_path, srt_path, font_path, emoji_font_path, font_size, text_color, logo_font_path, generated_caption="", caption_font_size=None):
    if not os.path.exists(srt_path):
        logging.error(f"Subtitle file not found: {srt_path}")
        return None
    def render_subtitle_image(text, video_size, font_path, emoji_font_path, initial_font_size, text_color, is_caption=False):
        """Render subtitle text as an image with word wrapping and dynamic font adjustment."""
        max_width = video_size[0] - 100 if is_caption else video_size[0] - 80
        font_size = initial_font_size
        emoji_scale_factor = 0.85
        base_img_height = 380 if is_caption else 180
        line_spacing = 5

        def get_char_metrics(draw, char, font):
            """Get comprehensive character metrics including ascent/descent"""
            bbox = draw.textbbox((0, 0), char, font=font)
            width = bbox[2] - bbox[0]
            height = bbox[3] - bbox[1]
            # Get font metrics for baseline calculations
            ascent, descent = font.getmetrics()
            return width, height, ascent, descent

        while True:
            font = ImageFont.truetype(font_path, font_size)
            emoji_font = ImageFont.truetype(emoji_font_path, int(font_size * emoji_scale_factor))
            draw = ImageDraw.Draw(Image.new("RGBA", (1, 1), (255, 255, 255, 0)))  # Dummy image

            lines = []
            current_line = ""
            max_line_ascent = 0
            max_line_descent = 0

            for word in text.split():
                test_line = f"{current_line} {word}".strip()
                
                # Calculate line width and metrics
                test_line_width = 0
                line_ascent = 0
                line_descent = 0
                
                for char in test_line:
                    is_emoji = char in emoji.EMOJI_DATA
                    char_font = emoji_font if is_emoji else font
                    width, height, ascent, descent = get_char_metrics(draw, char, char_font)
                    test_line_width += width
                    line_ascent = max(line_ascent, ascent)
                    line_descent = max(line_descent, descent)
                
                if test_line_width <= max_width:
                    current_line = test_line
                    max_line_ascent = line_ascent
                    max_line_descent = line_descent
                else:
                    # Store current line with its metrics
                    lines.append((current_line, max_line_ascent, max_line_descent))
                    
                    # Start new line with current word
                    current_line = word
                    max_line_ascent = 0
                    max_line_descent = 0
                    for char in word:
                        is_emoji = char in emoji.EMOJI_DATA
                        char_font = emoji_font if is_emoji else font
                        width, height, ascent, descent = get_char_metrics(draw, char, char_font)
                        max_line_ascent = max(max_line_ascent, ascent)
                        max_line_descent = max(max_line_descent, descent)

            if current_line:
                lines.append((current_line, max_line_ascent, max_line_descent))

            # Calculate total height needed including proper spacing and descenders
            total_text_height = sum(line[1] + line[2] for line in lines) + (len(lines) - 1) * line_spacing
            
            # Add padding for descenders and spacing
            required_height = total_text_height + 40  # Extra padding for safety
            
            if required_height > base_img_height and font_size > 12:
                font_size -= 2
            else:
                break

        # Use the calculated height or minimum base height
        actual_img_height = max(base_img_height, int(required_height))
        img = Image.new("RGBA", (video_size[0], actual_img_height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Center the text block vertically
        y_offset = (actual_img_height - total_text_height) // 2

        for line_text, line_ascent, line_descent in lines:
            # Calculate line width for centering
            line_width = sum(
                get_char_metrics(draw, char, emoji_font if char in emoji.EMOJI_DATA else font)[0]
                for char in line_text
            )
            x_offset = (video_size[0] - line_width) // 2
            
            # Use the line's ascent as the baseline reference
            baseline_y = y_offset + line_ascent
            
            for char in line_text:
                is_emoji = char in emoji.EMOJI_DATA
                char_font = emoji_font if is_emoji else font
                char_width, char_height, char_ascent, char_descent = get_char_metrics(draw, char, char_font)

                if is_emoji:
                    # Align emoji baseline with text baseline
                    # Adjust emoji position to align better with text
                    emoji_y_offset = int(font_size * 0.1) 
                    y_pos = baseline_y - char_ascent - emoji_y_offset 
                    draw.text((int(x_offset), int(y_pos)), char, font=char_font, fill=text_color, embedded_color=True)
                else:
                    # Regular text positioned at baseline
                    y_pos = baseline_y - char_ascent
                    draw.text((int(x_offset), int(y_pos)), char, font=char_font, fill=text_color)

                x_offset += char_width
            
            # Move to next line
            y_offset += line_ascent + line_descent + line_spacing

        return np.array(img)
    
    """Resize a video to 9:16 aspect ratio with white background, and overlay subtitles."""
    logging.info(f"Starting video resize and overlay: {input_video_path}")
    try:
        with tempfile.NamedTemporaryFile(suffix='.mp4', delete=False, dir=TEMP_DIR) as temp_audio:
            temp_audio_path = temp_audio.name

        # Load the custom font
        ImageFont.truetype(font_path, font_size)

        # Load the subtitles from the SRT file
        subtitles = pysrt.open(srt_path)

        with VideoFileClip(input_video_path) as video:

            logging.info(f"Original video dimensions: {video.size}")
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

            logging.info(f"Calculated dimensions: new_width={new_width}, new_height={new_height}")

            # Ensure dimensions are even
            new_width = new_width if new_width % 2 == 0 else new_width + 1
            new_height = new_height if new_height % 2 == 0 else new_height + 1

            logging.info(f"Adjusted dimensions for even values: new_width={new_width}, new_height={new_height}")

            # Create the resize effect
            resize_effect = Resize(new_size=(min(video.size[0], new_width),
                                 min(video.size[1], new_height)))

            # Apply it to the video
            resized_video = video.with_effects([resize_effect])

            logging.info(f"Resized video dimensions: {resized_video.size}")

            # Create background
            background = ColorClip(size=(new_width, new_height), color=(100, 65, 165), duration=video.duration)
            logging.info("Background clip created.")

            # Calculate position
            x_offset = (new_width - resized_video.size[0]) // 2
            y_offset = (new_height - resized_video.size[1]) // 2
            logging.info(f"Video position offsets: x_offset={x_offset}, y_offset={y_offset}")


                        # Set a much larger base caption font size
            caption_font_size = caption_font_size or 100  # Changed from font_size * 5 to fixed large size
            generated_caption = generated_caption.upper()
            generated_caption = remove_zero_width_emojis(generated_caption)
            generated_caption = generated_caption.replace('\uFE0F', '')
            # Move caption higher up - adjust these values to move it further up or down
            caption_margin_from_top = int(y_offset * 0.45)  
            caption_y_position = caption_margin_from_top

            caption_image = render_subtitle_image(
                generated_caption, (new_width, 400), font_path, emoji_font_path, caption_font_size, text_color="white", is_caption=True
            )
            caption_clip = ImageClip(caption_image, duration=video.duration).with_position(("center", caption_y_position))

            subtitle_clips = []

            # Create overlay clip OUTSIDE the loop so it always exists
            overlay_image_clip = (
                ImageClip(logo_font_path, duration=video.duration)
                .resized(height=280)  # Adjust height as needed
                .with_position(("right", "bottom"))
            )

            for sub in subtitles:
                start = (sub.start.hours * 3600 +
                        sub.start.minutes * 60 +
                        sub.start.seconds +
                        sub.start.milliseconds / 1000.0)
                end = (sub.end.hours * 3600 +
                    sub.end.minutes * 60 +
                    sub.end.seconds +
                    sub.end.milliseconds / 1000.0)

                if start >= video_duration or end > video_duration:
                    logging.warning(f"Skipping subtitle from {start}s to {end}s as it exceeds video duration {video_duration}s")
                    continue

                capitalized_text = (sub.text or "").upper().replace(".", "").strip()
                if not capitalized_text:
                    continue

                text_image = render_subtitle_image(
                    capitalized_text, (new_width, 120), font_path, emoji_font_path, font_size, text_color
                )

                subtitle_y_position = y_offset + resized_video.size[1]

                text_clip = (ImageClip(text_image)
                            .with_start(start)
                            .with_end(end)
                            .with_position(("center", subtitle_y_position)))

                subtitle_clips.append(text_clip)

            final_video = CompositeVideoClip([
                background,
                resized_video.with_position((x_offset, y_offset)),
                caption_clip,
                *subtitle_clips,
                overlay_image_clip
            ])

            # Set audio
            final_video.audio = video.audio

            final_video = final_video.subclipped(0, video_duration)

            # Write final video
            logging.info(f"Writing final video to: {output_video_path}")
            final_video.write_videofile(
                output_video_path,
                remove_temp=True,
                audio_codec="aac",
                audio=True,
                threads=0,
                preset="veryfast",
                bitrate="1000k", 
                ffmpeg_params=["-pix_fmt", "yuv420p", "-b:a", "96k"],
                temp_audiofile=temp_audio_path  # Use the guaranteed writable temp audio file
            )

        logging.info(f"Video processing complete: {output_video_path}")
        return output_video_path
    except Exception as e:
        logging.error(f"Error processing video: {e}")
        logging.error(traceback.format_exc())
        return None

def main(blob: func.InputStream) -> None:
    font_blob_name = 'Roobert-Bold.otf'
    font_size = 48
    text_color = (255, 235, 59)
    emoji_font_blob_name = 'seguiemj.ttf'
    logo_blob_name = 'trans-logo.png'

    # Generate a unique temporary directory for this execution
    temp_dir = tempfile.mkdtemp(prefix=f"video_processing_{uuid.uuid4().hex}_")

    try:
        # Initialize Blob Service Client
        blob_service_client = initialize_blob_service(storage_connection_string)
        if not blob_service_client:
            logging.error("Failed to initialize blob service.")
            return

        inbound_container_client = get_container_client(blob_service_client, inbound_container_name)
        outbound_container_client = get_container_client(blob_service_client, outbound_container_name)
        font_container_client = get_container_client(blob_service_client, font_container_name)
        logo_container_client = get_container_client(blob_service_client, logo_container_name)
        captions_container_client = get_container_client(blob_service_client, captions_container_name)
        srt_container_client = get_container_client(blob_service_client, srt_blob_container_name)

        # Get the name of the uploaded blob
        input_blob_name = blob.name
        if not input_blob_name.lower().endswith('.mp4'):
            logging.info(f"Skipping non-MP4 file: {input_blob_name}")
            return

        # Define paths for input and output files + SRT file
        input_file_path = os.path.join(temp_dir, input_blob_name)
        output_file_path = os.path.join(temp_dir, f'processed_{input_blob_name}')
        #output_srt_path = os.path.join(temp_dir, f"subtitles_{os.path.splitext(input_blob_name)[0]}.srt")
        font_path = os.path.join(temp_dir, font_blob_name)
        emoji_font_path = os.path.join(temp_dir, emoji_font_blob_name)
        logo_font_path = os.path.join(temp_dir, logo_blob_name)

        # Ensure the directories exist
        os.makedirs(os.path.dirname(input_file_path), exist_ok=True)
        os.makedirs(os.path.dirname(output_file_path), exist_ok=True)
        os.makedirs(os.path.dirname(font_path), exist_ok=True)
        os.makedirs(os.path.dirname(emoji_font_path), exist_ok=True)
        os.makedirs(os.path.dirname(logo_font_path), exist_ok=True)

        # Download the inbound blob
        if not download_blob_with_retries(blob, input_file_path):
            logging.error("Blob download failed. Aborting processing.")
            return

        # Download font blob to temp
        logging.info(f"Downloading font {font_blob_name} to: {font_path}")
        download_blob(font_container_client, font_blob_name, font_path)

        logging.info(f"Downloading emoji font {emoji_font_blob_name} to: {emoji_font_path}")
        download_blob(font_container_client, emoji_font_blob_name, emoji_font_path)

        # Download the logo blob to temp
        logging.info(f"Downloading logo {logo_blob_name} to: {logo_font_path}")
        download_blob(logo_container_client, logo_blob_name, logo_font_path)

        # Handle SRT file based on aiGeneratedSubtitles flag
        srt_blob_name = f"{os.path.splitext(input_blob_name.removeprefix('inbound/'))[0]}.{blob_srt_language}.srt"
        srt_path = os.path.join(temp_dir, srt_blob_name)

        if ai_generated_subtitles:
            # Generate subtitles using Azure Speech Service
            logging.info(f"Generating subtitles for video: {input_blob_name}")
            try:
                transcribe_video_to_srt(input_file_path, speech_key, speech_service_region, srt_path)
                # Upload the generated SRT to the SRT container for future use
                with open(srt_path, 'rb') as srt_file:
                    srt_container_client.upload_blob(
                        name=srt_blob_name,
                        data=srt_file,
                        overwrite=True
                    )
                logging.info(f"Generated SRT uploaded to blob: {srt_blob_name}")
            except Exception as e:
                logging.error(f"Failed to generate subtitles: {e}")
                # Create empty SRT file as fallback
                with open(srt_path, "w", encoding="utf-8") as f:
                    f.write("")
        else:
            # Extract subtitles from blob alongside the video
            try:
                download_blob(srt_container_client, srt_blob_name, srt_path)
                logging.info(f"Downloaded existing SRT blob: {srt_blob_name}")
            except Exception as e:
                logging.error(f"Error downloading SRT blob: {e} creating empty SRT file instead.")
                # Create an empty SRT file if download fails
                with open(srt_path, "w", encoding="utf-8") as f:
                    f.write("")

        # Read the contents of the SRT file
        srt_contents = ""
        if os.path.exists(srt_path):
            with open(srt_path, 'r', encoding='utf-8') as srt_file:
                srt_contents = srt_file.read()
        else:
            logging.error(f"Failed to locate SRT file at: {srt_path}")
            return

        # Generate an on-screen caption to act as a visual hook
        generated_emojis = generate_emojis(os.path.splitext(input_blob_name)[0], srt_contents, client, openai_deployment)
        onscreen_title = os.path.splitext(input_blob_name)[0][len("inbound/"):]
        generated_onscreen_caption = onscreen_title + " " + generated_emojis
        logging.info(f"Generated caption: {generated_onscreen_caption}")

        # Generate the Instagram caption and place it into the caption blob container
        generated_instagram_caption = generate_caption(onscreen_title, srt_contents, client, openai_deployment)

        # Process video
        logging.info(f"Processing video: {onscreen_title}")
        processed_video_path = resize_and_overlay_video(
            input_file_path, output_file_path, srt_path, font_path, emoji_font_path, 
            font_size, text_color, logo_font_path, generated_onscreen_caption
        )

        captions_container_client.upload_blob(
            name=f"{onscreen_title}.txt",
            data=generated_instagram_caption.encode("utf-8"),
            overwrite=True  # or False if you don't want to overwrite existing files
        )      

        logging.info("Caption saved to blob '%s' in container '%s'", f"{onscreen_title}.txt", captions_container_name)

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
        # Call the blob deletion function
        delete_blob(inbound_container_client, blob.name)