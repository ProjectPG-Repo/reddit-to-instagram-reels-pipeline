import logging
import os
import re
from typing import List, Optional

import praw

from ..Models.video_processing_config import RedditPost


class RedditService:
    def __init__(self):
        self.reddit = praw.Reddit(
            client_id=os.getenv('RedditClientId'),
            client_secret=os.getenv('RedditClientSecret'),
            user_agent=os.getenv('RedditUser')
        )
        subreddit_name = os.getenv('RedditSubreddit', 'livestreamfail')
        self.subreddit = self.reddit.subreddit(subreddit_name)
        
        # Parse allowed resolutions from environment variable (comma-separated widthxheight pairs)
        allowed_resolutions_str = os.getenv('AllowedVideoResolutions', '854x480,1280x720,1920x1080')
        self.allowed_resolutions = self._parse_resolutions(allowed_resolutions_str)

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

        for post in self.subreddit.hot(limit=20):
            # Skip NSFW or low-upvote posts
            if post.over_18 or post.score < 400:
                continue

            # Only accept livestream platform links
            if not any(platform in post.url for platform in ["twitch.tv", "youtube.com", "kick.com", "v.redd.it"]):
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
                media=getattr(post, 'media', None)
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
            # Get the actual PRAW submission object
            submission = self.reddit.submission(url=post.reddit_url)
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

                if (width, height) not in self.allowed_resolutions:
                    logging.info(f"Skipping post: {post.title} (Resolution: {width}x{height} not in allowed resolutions)")
                    return False

                if duration > 90:
                    logging.info(f"Skipping post: {post.title} (Duration: {duration}s exceeds 90 seconds)")
                    return False

                return True
        except Exception as e:
            logging.warning(f"Could not check duration for {post.title}: {e}")
            return False

        return False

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

    def _parse_resolutions(self, resolutions_str: str) -> List[tuple]:
        """
        Parse comma-separated resolution strings into list of (width, height) tuples.
        
        Args:
            resolutions_str: Comma-separated resolutions like "854x480,1280x720,1920x1080"
            
        Returns:
            List of (width, height) tuples
        """
        resolutions = []
        for res in resolutions_str.split(','):
            res = res.strip()
            if 'x' in res:
                try:
                    width, height = map(int, res.split('x'))
                    resolutions.append((width, height))
                except ValueError:
                    logging.warning(f"Invalid resolution format: {res}, skipping")
            else:
                logging.warning(f"Invalid resolution format: {res}, expected format like '1280x720'")
        return resolutions if resolutions else [(854, 480), (1280, 720), (1920, 1080)]