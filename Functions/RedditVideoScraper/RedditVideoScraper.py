import datetime
import logging
import azure.functions as func

def main(RedditVideoScraperTimer: func.TimerRequest) -> None:
    logging.info('Hello World - Timer function executed')
