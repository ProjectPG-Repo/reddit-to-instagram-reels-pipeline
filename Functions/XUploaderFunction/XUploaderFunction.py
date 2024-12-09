import logging
import tweepy
import azure.functions as func
import os
import random

def upload_media(api, media_path):
    try:
        # Upload media using the v1.1 endpoint with OAuth 1.0a
        media = api.media_upload(media_path)
        return media.media_id
    except tweepy.TweepError as e:
        logging.error(f"Error uploading media: {e}")
        return None

def post_tweet_with_media(client, status_text, media_ids):
    try:
        # Post the tweet with media using create_tweet on v2 endpoint with OAuth 1.0a User Context
        response = client.create_tweet(text=status_text, media_ids=media_ids)
        return f"Tweet with media posted successfully. Tweet ID: {response.data['id']}"
    except tweepy.TweepError as e:
        logging.error(f"Error posting tweet: {e}")
        return f"Error posting tweet: {e}"

def main(blob: func.InputStream):
    logging.info(f"Processing blob\nName: {blob.name}\nSize: {blob.length} bytes")

    # Twitter API credentials from environment variables
    api_key = os.getenv('XAPIKey')
    api_secret_key = os.getenv('XAPISecretKey')
    access_token = os.getenv('XAccessToken')
    access_token_secret = os.getenv('XAccessTokenSecret')

    if not (api_key and api_secret_key and access_token and access_token_secret):
        logging.error("Twitter API credentials are missing.")
        return

    # Initialize Tweepy client with OAuth 1.0a User Context (no Bearer Token needed)
    client = tweepy.Client(
        consumer_key=api_key,
        consumer_secret=api_secret_key,
        access_token=access_token,
        access_token_secret=access_token_secret
    )
    api = tweepy.API(tweepy.OAuth1UserHandler(api_key, api_secret_key, access_token, access_token_secret))

    # Generate the tweet text based on the blob name
    blob_name = blob.name.split('/')[-1]
    tweet_text = blob_name.removesuffix('.mp4')

    # Retrieve tags from function app settings
    tags = os.getenv('xTags', '').split()

    # Select a subset of tags (e.g., up to 5 tags) if available
    selected_tags = random.sample(tags, min(8, len(tags))) if tags else ["#twitter"]  # Fallback if no tags are available
    selected_tags_string = ' '.join(selected_tags)

    # Construct the tweet text with tags, ensuring it doesn't exceed 280 characters
    combined_text = f"{tweet_text} {selected_tags_string}"
    if len(combined_text) > 280:
        combined_text = combined_text[:276] + "..."  # Truncate if it exceeds the limit

    logging.info(f"Generated tweet text: {combined_text}")

    # Save blob to a temporary file for media upload
    media_path = f"/tmp/{blob_name}"
    with open(media_path, "wb") as media_file:
        media_file.write(blob.read())

    # Upload media to Twitter and get media_id
    media_id = upload_media(api, media_path)
    if not media_id:
        logging.error("Failed to upload media.")
        return

    # Post tweet with media_id using v2 create_tweet endpoint with OAuth 1.0a User Context
    result = post_tweet_with_media(client, combined_text, [media_id])

    logging.info(result)
