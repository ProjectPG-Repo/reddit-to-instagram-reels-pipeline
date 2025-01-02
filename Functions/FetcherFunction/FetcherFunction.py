import logging
import azure.functions as func
import os
import praw

reddit = praw.Reddit(
    client_id = os.getenv('RedditClientId'),
    client_secret = os.getenv('RedditClientSecret'),
    user_agent = os.getenv('RedditUser')
)

def main(req: func.HttpRequest) -> func.HttpResponse:
    logging.info('Python HTTP trigger function processed a request.')

    return func.HttpResponse(
        "Hello, World!",
        status_code=200
    )
