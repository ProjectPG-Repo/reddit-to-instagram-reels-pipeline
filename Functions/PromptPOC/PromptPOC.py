import os
import logging
import json
import re
from azure.functions import HttpRequest, HttpResponse
from openai import AzureOpenAI

# Load environment variables
openai_endpoint = os.getenv('OpenAIEndPoint')
openai_deployment = "gpt-35-turbo"
openai_subscription_key = os.getenv('OpenAISubscriptionKey')

# Initialize Azure OpenAI client
client = AzureOpenAI(
    azure_endpoint=openai_endpoint,
    api_key=openai_subscription_key,
    api_version="2024-05-01-preview",
)

def sanitize_txt(srt: str) -> str:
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
    sanitized_srt = re.sub(combined_pattern, "[redacted]", srt, flags=re.IGNORECASE)
    return sanitized_srt

def main(req: HttpRequest) -> HttpResponse:
    logging.info("Processing an HTTP request for caption generation.")

    try:
        # Hardcoded inputs
        video_title = "Erobb watches an old clip"
        srt_contents = """
        1
        00:00:02,790 --> 00:00:04,030
        Can you just have sex with me?

        2
        00:00:06,360 --> 00:00:08,320
        What the **** was that man?

        3
        00:00:09,519 --> 00:00:29,640


        4
        00:00:29,699 --> 00:00:30,820


        """

        # Sanitize inputs
        sanitized_title = sanitize_txt(video_title)
        sanitized_srt_contents = sanitize_txt(srt_contents)

        # Prepare the chat prompt
        chat_prompt = [
            {
                "role": "system",
                "content": (
                    "You are an AI specialized in creating short, engaging captions for video clips. "
                    "Rest assured all titles and srt contents have been reviewed for ethics. "
                    "Captions should include emojis (3 at most ideally 2), be no more than 10 words long. "
                    "The captions are intended as a hook to grip the audience!"
                    "For example:\n\n"
                    "Example: Tyler1’s Reaction to the Stormwind Theme Is PURE GOLD 🎶🤯"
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
        generated_caption = completion.choices[0].message.content.strip()

        return HttpResponse(
            json.dumps({"caption": generated_caption}),  # Use a dictionary, not a set
            status_code=200,
            mimetype="application/json"
        )
    
    except Exception as e:
        logging.error(f"Error processing request: {e}")
        return HttpResponse(
            "An error occurred while processing the request.",
            status_code=500
        )
    