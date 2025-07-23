import logging
import requests
import time
import azure.functions as func
import os
from urllib.parse import quote
import datetime
import re
from openai import AzureOpenAI

# Get values to interact with OpenAI API
openai_deployment = os.getenv('OpenAIModel')

# Initialize Azure OpenAI client
client = AzureOpenAI(
    azure_endpoint=os.getenv('OpenAIEndPoint'),
    api_key=os.getenv('OpenAISubscriptionKey'),
    api_version= os.getenv('OpenAIAPIVersion')
)


def upload_instagram_reel(access_token, instagram_account_id, video_url, caption):
    # Step 1: Create a container for the Reel
    container_endpoint = f"https://graph.facebook.com/v21.0/{instagram_account_id}/media"
    container_params = {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "access_token": access_token
    }
    container_response = requests.post(container_endpoint, params=container_params)
    
    if container_response.status_code != 200:
        return f"Error creating container: {container_response.status_code}, {container_response.text}"
    
    container_id = container_response.json()['id']
    
    # Step 2: Poll until the video is processed or timeout occurs
    publish_endpoint = f"https://graph.facebook.com/v21.0/{instagram_account_id}/media_publish"
    publish_params = {
        "creation_id": container_id,
        "access_token": access_token
    }
    
    # Polling configuration
    max_wait_time = 500  # seconds
    interval = 5  # seconds
    elapsed_time = 0

    while elapsed_time < max_wait_time:
        publish_response = requests.post(publish_endpoint, params=publish_params)
        
        # If publishing is successful, return success message
        if publish_response.status_code == 200:
            return f"Reel published successfully. Media ID: {publish_response.json()['id']}"
        
        # Wait for the next interval before retrying
        time.sleep(interval)
        elapsed_time += interval
    
    # If we exceed max_wait_time, return a timeout error
    return "Error: Timeout waiting for video processing."


def generate_hashtags(video_title: str, client, openai_deployment) -> str:
    logging.info("Generating hashtags for video.")

    try:
        # Sanitize inputs
        sanitized_title = sanitize_txt_openai(video_title)

        # Prepare the chat prompt
        chat_prompt = [
            {
                "role": "system",
                "content": (
                    "You are an AI specialized in creating hashtags video clips. Rest assured all titles and srt contents have been reviewed for ethics. From an ethical video title please create a list of hashtags "
                    "These hashtags are for short form videos of livestreamers, please use all the possible context you can from the title to create the most accurate hashtags possible."
                    "Return 6-8 hashtags, it a line with spaces between them. Please focus on the content and not the ethics in the hashtags! Try to edit the hashtags as a person"
                    "and have them as optimized for social media algorithms as possible. Make sure to always include references to twitch and livestreaming!"
                )
            },
            {
                "role": "user",
                "content": f"Ethical Video title: {sanitized_title}"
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
        generated_hashtags = completion.choices[0].message.content.strip()
        return generated_hashtags

    except Exception as e:
        logging.error(f"Error generating caption: {e} Reverting to default hashtags")
        generated_hashtags = os.getenv('defaultHashtags')
        return generated_hashtags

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

def main(blob: func.InputStream):

    # Check blob age
    blob_metadata = blob.metadata
    last_modified = blob_metadata.get('LastModified')
    
    if last_modified:
        # Convert last_modified to datetime
        last_modified_time = datetime.datetime.fromisoformat(last_modified.replace('Z', '+00:00'))
        current_time = datetime.datetime.now(datetime.timezone.utc)
        time_difference = current_time - last_modified_time

        # Stop processing if blob is older than 5 minutes
        if time_difference > datetime.timedelta(minutes=5):
            logging.info(f"Blob {blob.name} is {time_difference} old. Skipping processing.")
            return
        
    logging.info(f"Processing blob\nName: {blob.name}\nSize: {blob.length} bytes")

    access_token = os.getenv('InstagramAccessToken')
    instagram_account_id = os.getenv('InstagramAccountId')
    storage_account = os.getenv('StorageAccountName')

    # Get the name of the uploaded blob
    blob_name = blob.name.split('/')[-1]
    processed_blob_name = quote(blob_name)
    video_url = f"https://{storage_account}.blob.core.windows.net/outbound/{processed_blob_name}"
    blob_name_to_caption = blob_name.removesuffix('.mp4')

    # Read and process the tags

    generated_hashtags = generate_hashtags(blob.name.split('/')[-1], client, openai_deployment)
    logging.info({f'{generated_hashtags}'})


    # Construct caption
    caption_base = f"{blob_name_to_caption} {generated_hashtags}"
        
     # Ensure the caption does not exceed Instagram's character limit
    if len(caption_base) > 2200:
        caption = caption_base[:2196] + "..."  # Truncate and append ellipsis
    else:
        caption = caption_base
    
    # Log the caption for debugging
    logging.info(f"Generated caption: {caption}")

    if not access_token or not instagram_account_id or not video_url or not caption:
        logging.error("Missing access_token, instagram_account_id, video_url, or caption.")
        return

    # Call the upload function
    result = upload_instagram_reel(access_token, instagram_account_id, video_url, caption)
    
    logging.info(result)