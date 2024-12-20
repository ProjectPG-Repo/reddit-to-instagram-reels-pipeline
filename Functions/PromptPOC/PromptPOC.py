import logging
import azure.functions as func
import os

endpoint = os.getenv('OpenAIEndPoint')
deployment = os.getenv('OpenAIDModel')
subscription_key = os.getenv('OpenAISubscriptionKey')

def main(req: func.HttpRequest) -> func.HttpResponse:
    logging.info('Python HTTP trigger function processed a request.')

    return func.HttpResponse(
        "Hello, World!",
        status_code=200
    )
