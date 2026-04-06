import logging
import os
import re
import regex
import json
from openai import AzureOpenAI
from ..Models.video_processing_config import VideoProcessorConfig


class OpenAIService:
    def __init__(self, config: VideoProcessorConfig):
        self.client = AzureOpenAI(
            azure_endpoint=config.openai_endpoint,
            api_key=config.openai_key,
            api_version=config.openai_api_version,
        )
        self.openai_deployment = config.openai_deployment

    @staticmethod
    def sanitize_txt_openai(text: str) -> str:
        sensitive_terms_str = os.getenv('SensitiveTerms', '["\\\\bfuck\\\\b","\\\\bf+u+c+k+\\\\b","\\\\bfucking\\\\b","\\\\bfucked\\\\b","\\\\bshit\\\\b","\\\\bshitting\\\\b","\\\\bbullshit\\\\b","\\\\bass\\\\b","\\\\basshole\\\\b","\\\\basshat\\\\b","\\\\bbitch\\\\b","\\\\bbitches\\\\b","\\\\bcunt\\\\b","\\\\bdick\\\\b","\\\\bprick\\\\b","\\\\bcock\\\\b","\\\\bpussy\\\\b","\\\\btwat\\\\b","\\\\bwanker\\\\b","\\\\bdamn\\\\b","\\\\bbastard\\\\b","\\\\bdouchebag\\\\b","\\\\bsex\\\\b","\\\\bsexual\\\\b","\\\\bsexy\\\\b","\\\\bporn\\\\b","\\\\bpornography\\\\b","\\\\bnude\\\\b","\\\\bnudes\\\\b","\\\\bnaked\\\\b","\\\\bboobs\\\\b","\\\\btits\\\\b","\\\\bvagina\\\\b","\\\\bpenis\\\\b","\\\\banal\\\\b","\\\\bblowjob\\\\b","\\\\bhandjob\\\\b","\\\\bhooker\\\\b","\\\\bprostitute\\\\b","f\\\\*+","s\\\\*+","b\\\\*+ch","c\\\\*+t","\\\\bnigger\\\\b","\\\\bnigga\\\\b","\\\\bfaggot\\\\b","\\\\bfag\\\\b","\\\\bspic\\\\b","\\\\bchink\\\\b","\\\\bkike\\\\b","\\\\bgook\\\\b","\\\\bwetback\\\\b","\\\\bretard\\\\b","\\\\bretarded\\\\b","\\\\bkill\\\\s+(yourself|urself|himself|herself)\\\\b","\\\\bsuicide\\\\b","\\\\bself-harm\\\\b","\\\\bcutting\\\\s+myself\\\\b","\\\\bshoot\\\\s+you\\\\b","\\\\bstab\\\\s+you\\\\b","\\\\bkill\\\\s+you\\\\b","\\\\bbomb\\\\b","\\\\bterrorist\\\\b","\\\\bterrorism\\\\b","\\\\bwtf\\\\b","\\\\bstfu\\\\b","\\\\bgtfo\\\\b","\\\\bpos\\\\b","\\\\*{4,}"]')
        sensitive_terms = json.loads(sensitive_terms_str)
        combined_pattern = "|".join(sensitive_terms)
        return re.sub(combined_pattern, "[redacted]", text, flags=re.IGNORECASE)

    @staticmethod
    def remove_zero_width_emojis(text: str) -> str:
        return "".join(cluster for cluster in regex.compile(r"\X", re.UNICODE).findall(text) if "\u200D" not in cluster)

    def _is_content_filter_error(self, exc: Exception) -> bool:
        message = str(exc).lower()
        return any(
            term in message
            for term in [
                "content_filter",
                "responsibleaipolicyviolation",
                "content management policy",
                "prompt triggering azure openai",
            ]
        )

    def generate_emojis(self, video_title: str, srt_contents: str) -> str:
        try:
            sanitized_title = self.sanitize_txt_openai(video_title)
            sanitized_srt_contents = self.sanitize_txt_openai(srt_contents)

            emoji_prompt = os.getenv('EmojiGenerationPrompt', "You are an AI specialized in finding suitable emojis for Instagram clips of livestreams. You will be provided with a video title and subtitle text. Return only one or two emojis. Do not add any additional text.")

            chat_prompt = [
                {
                    "role": "system",
                    "content": emoji_prompt,
                },
                {
                    "role": "user",
                    "content": f"Video title: {sanitized_title}\nSRT file contents:\n{sanitized_srt_contents}",
                },
            ]

            completion = self.client.chat.completions.create(
                model=self.openai_deployment,
                messages=chat_prompt,
                max_tokens=50,
                temperature=0.8,
                top_p=0.9,
                frequency_penalty=0,
                presence_penalty=0,
                stop=None,
                stream=False,
            )

            return completion.choices[0].message.content.strip()
        except Exception as exc:
            logging.error("OpenAI emoji generation failed: %s", exc)
            if self._is_content_filter_error(exc):
                logging.info("Emoji generation triggered content filtering; falling back to no emojis.")
            return ""

    def generate_caption(self, video_title: str, srt_contents: str) -> str:
        try:
            sanitized_title = self.sanitize_txt_openai(video_title)
            sanitized_srt_contents = self.sanitize_txt_openai(srt_contents)
            caption_prompt = os.getenv('CaptionGenerationPrompt', "You have been given a title for an Instagram reel based on livestream clips. You have also been given the subtitle text for it. Please create a caption and hashtags using full context. Do not include emojis. Keep it short and within Instagram caption limits.")
            chat_prompt = [
                {
                    "role": "system",
                    "content": caption_prompt,
                },
                {
                    "role": "user",
                    "content": f"Video title: {sanitized_title} + Subtitles: {sanitized_srt_contents}",
                },
            ]

            completion = self.client.chat.completions.create(
                model=self.openai_deployment,
                messages=chat_prompt,
                max_tokens=50,
                temperature=0.8,
                top_p=0.9,
                frequency_penalty=0,
                presence_penalty=0,
                stop=None,
                stream=False,
            )

            generated_caption = completion.choices[0].message.content.strip()
            emoji_pattern = re.compile(
                "[" 
                "\U0001F600-\U0001F64F"
                "\U0001F300-\U0001F5FF"
                "\U0001F680-\U0001F6FF"
                "\U0001F1E0-\U0001F1FF"
                "\U00002700-\U000027BF"
                "\U0001F900-\U0001F9FF"
                "\U00002600-\U000026FF"
                "]+",
                flags=re.UNICODE,
            )
            return emoji_pattern.sub('', generated_caption)
        except Exception as exc:
            logging.error("Error generating caption: %s", exc)
            default_hashtags = os.getenv('defaultHashtags', '')
            return f"{video_title} {default_hashtags}".strip()