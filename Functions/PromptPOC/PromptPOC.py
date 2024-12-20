import logging
import azure.functions as func
import os

endpoint = os.getenv('OpenAIEndPoint')
deployment = os.getenv('OpenAIModel')
subscription_key = os.getenv('OpenAISubscriptionKey')

def main(req: func.HttpRequest) -> func.HttpResponse:
    logging.info('Python HTTP trigger function processed a request.')

    # Constructing the response with variable values
    response_content = (
        f"Endpoint: {endpoint}\n"
        f"Deployment: {deployment}\n"
        f"Subscription Key: {subscription_key}\n"
    )

    return func.HttpResponse(
        response_content,
        status_code=200
    )
