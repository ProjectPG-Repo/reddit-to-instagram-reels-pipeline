import logging
import os
import re
from typing import List, Optional

import praw

from ..Models.video_processing_config import RedditPost


class RedditService:
    def __init__(self):
        self.reddit_client_id = os.getenv('RedditClientId')
        self.reddit_client_secret = os.getenv('RedditClientSecret')
        self.reddit_user_agent = os.getenv('RedditUser')
        self.subreddit_name = os.getenv('RedditSubreddit', 'livestreamfail')
        self.hot_limit = int(os.getenv('RedditQueryLimit', '20'))
        self.min_score = int(os.getenv('RedditMinScore', '400'))
        self.allowed_link_platforms = self._parse_comma_separated_values(
            os.getenv('RedditAllowedLinkPlatforms', 'twitch.tv,youtube.com,kick.com,v.redd.it')
        )
        self.max_video_duration_seconds = int(os.getenv('RedditMaxVideoDurationSeconds', '90'))
        self.allowed_aspect_ratio = self._parse_aspect_ratio(os.getenv('AllowedVideoAspectRatio', '16x9'))
        self.aspect_ratio_tolerance = float(os.getenv('RedditAspectRatioTolerance', '0.02'))

        self._validate_config()

        self.reddit = praw.Reddit(
            client_id=self.reddit_client_id,
            client_secret=self.reddit_client_secret,
            user_agent=self.reddit_user_agent
        )
        self.subreddit = self.reddit.subreddit(self.subreddit_name)

    def find_video_posts(self, desired_video_count: int, processed_blobs: List[str]) -> List[RedditPost]:
        """
        Find video posts in the subreddit that haven't been processed yet.

        Args:
            desired_video_count: How many video posts we want to find
            processed_blobs: List of already processed blob names

        Returns:
            List of RedditPost objects
        """
        video_posts = []

        for post in self.subreddit.hot(limit=self.hot_limit):
            # Skip NSFW or low-upvote posts
            if post.over_18 or post.score < self.min_score:
                continue

            # Only accept livestream platform links
            if not any(platform in post.url for platform in self.allowed_link_platforms):
                continue

            # Check duration and resolution for v.redd.it videos
            if "v.redd.it" in post.url:
                if not self._is_valid_reddit_video(post):
                    continue

            sanitized_title = self._sanitize_title(post.title)
            blob_name = f"{sanitized_title}.txt"

            # Skip if already uploaded
            if blob_name in processed_blobs:
                logging.info(f"Found already processed post: {post.title}")
                continue

            # Create RedditPost object
            reddit_post = RedditPost(
                title=post.title,
                url=post.url,
                reddit_url=post.permalink,
                score=post.score,
                over_18=post.over_18,
                media=getattr(post, 'media', None),
                praw_post=post
            )

            video_posts.append(reddit_post)
            logging.info(f"Found post: {post.title} (Score: {post.score})")

            # Stop if we've found enough
            if len(video_posts) >= desired_video_count:
                break

        return video_posts

    def get_mirror_link(self, post: RedditPost) -> Optional[str]:
        """
        Extract mirror link from the first pinned moderator comment.

        Args:
            post: RedditPost object

        Returns:
            Mirror link if found, None otherwise
        """
        try:
            # Use the stored PRAW post object
            submission = post.praw_post
            submission.comments.replace_more(limit=0)  # Load all top-level comments

            for comment in submission.comments:
                # Check if comment is pinned and by moderator
                if comment.stickied and comment.distinguished == 'moderator':
                    # Use regex to find arazu.io URLs
                    urls = re.findall(r'https?://(?:www\.)?arazu\.io/[^\s\)\]]*', comment.body)
                    if urls:
                        return urls[0]  # Return the first arazu.io URL found
        except Exception as e:
            logging.error(f"Error getting mirror link for post '{post.title}': {e}")
        return None

    def _is_valid_reddit_video(self, post) -> bool:
        """Check if a Reddit video meets our criteria."""
        try:
            if post.media and 'reddit_video' in post.media:
                duration = post.media['reddit_video'].get('duration', 0)
                height = post.media['reddit_video'].get('height', 0)
                width = post.media['reddit_video'].get('width', 0)

                if not self._is_allowed_aspect_ratio(width, height):
                    logging.info(f"Skipping post: {post.title} (Resolution: {width}x{height} not {self.allowed_aspect_ratio[0]}:{self.allowed_aspect_ratio[1]})")
                    return False

                if duration > self.max_video_duration_seconds:
                    logging.info(f"Skipping post: {post.title} (Duration: {duration}s exceeds {self.max_video_duration_seconds} seconds)")
                    return False

                return True
        except Exception as e:
            logging.warning(f"Could not check duration for {post.title}: {e}")
            return False

        return False

    def _is_allowed_aspect_ratio(self, width: int, height: int) -> bool:
        """Return True if the video is approximately 16:9."""
        if width <= 0 or height <= 0:
            return False

        target_ratio = self.allowed_aspect_ratio[0] / self.allowed_aspect_ratio[1]
        actual_ratio = width / height
        return abs(actual_ratio - target_ratio) <= self.aspect_ratio_tolerance

    def _validate_config(self) -> None:
        required_values = [
            ('RedditClientId', self.reddit_client_id),
            ('RedditClientSecret', self.reddit_client_secret),
            ('RedditUser', self.reddit_user_agent)
        ]
        missing = [name for name, value in required_values if not value]
        if missing:
            raise ValueError(f"Missing required Reddit environment variables: {', '.join(missing)}")

    def _parse_aspect_ratio(self, aspect_ratio_str: str) -> tuple:
        if 'x' not in aspect_ratio_str:
            raise ValueError(f"Invalid aspect ratio format: {aspect_ratio_str}. Expected '16x9'.")
        width, height = aspect_ratio_str.split('x')
        return int(width), int(height)

    def _parse_comma_separated_values(self, value: str) -> List[str]:
        return [item.strip() for item in value.split(',') if item.strip()]

    def _sanitize_title(self, title: str) -> str:
        """
        Sanitize the title for use as a filename.

        Args:
            title: Original title

        Returns:
            Sanitized title
        """
        # Remove newlines and carriage returns
        title = title.replace('\n', ' ').replace('\r', ' ')
        # Replace multiple spaces with single space
        title = re.sub(r'\s+', ' ', title)
        # Remove invalid filename characters
        invalid_chars = '<>:"/\\|?*'
        for char in invalid_chars:
            title = title.replace(char, '')
        return title.strip()
