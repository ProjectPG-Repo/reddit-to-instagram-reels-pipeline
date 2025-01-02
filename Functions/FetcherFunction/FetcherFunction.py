import logging
import azure.functions as func
import os
import praw

reddit = praw.Reddit(
    client_id = os.getenv('RedditClientId'),
    client_secret = os.getenv('RedditClientSecret'),
    user_agent = os.getenv('RedditUser')
)

subreddit = reddit.subreddit('livestreamfail')

def main(req: func.HttpRequest) -> func.HttpResponse:
    for post in subreddit.top(limit=3, time_filter='day'):
    # Check if the post links to a Twitch, YouTube, or Kick video
        if any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com"]): # "v.redd.it" To add support for later
            logging.info(f"Found a video post:")
            logging.info(f"Title: {post.title}")
            logging.info(f"URL: {post.url}")

    return func.HttpResponse(
        f"Title: {post.title}",
        status_code=200
    )
