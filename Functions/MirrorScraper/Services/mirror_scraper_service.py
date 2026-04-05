import logging
import os
import tempfile
import uuid
from typing import List

from .reddit_service import RedditService
from .video_download_service import VideoDownloadService
from .subtitle_service import SubtitleService
from .blob_service import BlobService
from ..Models.video_processing_config import RedditPost, ProcessingResult


class MirrorScraperService:
    def __init__(self):
        # Create a unique temporary directory for this invocation
        self.temp_dir = tempfile.mkdtemp(prefix=f"reddit_scraper_{uuid.uuid4().hex}_")
        os.environ["IMAGEIO_TEMP"] = self.temp_dir
        os.environ["TMPDIR"] = self.temp_dir

        # Initialize services
        self.reddit_service = RedditService()
        self.blob_service = BlobService(os.getenv('AzureWebJobsStorage'))

        # Configuration
        self.inbound_container = os.getenv('inboundBlobStorage')
        self.processed_container = os.getenv('alreadyprocessedBlobStorage')
        self.srt_container = os.getenv('srtBlobStorage')
        self.srt_language = os.getenv('blobSRTLanguage', 'en')
        self.desired_video_count = int(os.getenv('RedditDesiredVideoCount', '5'))
        self.max_processing_videos = int(os.getenv('RedditMaxProcessingVideos', '2'))

        # Validate required environment variables
        self._validate_config()

    def _validate_config(self) -> None:
        """Validate that all required environment variables are set."""
        required_vars = [
            'AzureWebJobsStorage',
            'inboundBlobStorage',
            'alreadyprocessedBlobStorage',
            'srtBlobStorage'
        ]

        missing = [var for var in required_vars if not os.getenv(var)]
        if missing:
            raise ValueError(f"Missing required environment variables: {', '.join(missing)}")

    def run_scraping_cycle(self) -> List[ProcessingResult]:
        """
        Run the complete scraping cycle: find posts, download videos, upload to blob storage.

        Returns:
            List of processing results
        """
        # Get list of already processed posts
        processed_blobs = self.blob_service.get_processed_blobs(self.processed_container)

        # Find new video posts
        posts = self.reddit_service.find_video_posts(desired_video_count=self.desired_video_count, processed_blobs=processed_blobs)
        if not posts:
            logging.warning("No video posts found.")
            return []

        # Only process the top videos to avoid timeout
        posts_to_process = posts[:self.max_processing_videos]

        # Log which posts are being selected
        if len(posts_to_process) > 0:
            logging.info(f"Selected: {posts_to_process[0].title} (Score: {posts_to_process[0].score}) (Most upvotes)")
        if len(posts_to_process) > 1:
            logging.info(f"Selected: {posts_to_process[1].title} (Score: {posts_to_process[1].score}) (Runner-up)")

        results = []

        with tempfile.TemporaryDirectory() as temp_dir:
            video_service = VideoDownloadService(temp_dir)
            subtitle_service = SubtitleService(self.srt_language)

            for index, post in enumerate(posts_to_process):
                result = self._process_post(post, index, temp_dir, video_service, subtitle_service)
                results.append(result)

        # Log summary
        success_count = sum(1 for r in results if r.status == "success")
        logging.info("Processed %d posts. Successfully downloaded and uploaded %d videos.", len(posts), success_count)

        for result in results:
            logging.info("Result: %s", {
                "title": result.title,
                "url": result.url,
                "blob_name": result.blob_name,
                "srt_blob_name": result.srt_blob_name,
                "status": result.status,
                "error": result.error
            })

        return results

    def _process_post(self, post: RedditPost, index: int, temp_dir: str,
                     video_service: VideoDownloadService, subtitle_service: SubtitleService) -> ProcessingResult:
        """
        Process a single Reddit post: get mirror link, download video and subtitles, upload to blob storage.

        Args:
            post: RedditPost to process
            index: Index for temporary file naming
            temp_dir: Temporary directory for processing
            video_service: Service for video downloading
            subtitle_service: Service for subtitle handling

        Returns:
            ProcessingResult with outcome
        """
        try:
            # Get mirror link
            mirror_url = self.reddit_service.get_mirror_link(post)
            if not mirror_url:
                logging.warning(f"No mirror found for post: {post.title}")
                return ProcessingResult(
                    title=post.title,
                    url=post.url,
                    status="failed",
                    error="No mirror link found"
                )

            # Prepare file paths
            video_file_path = os.path.join(temp_dir, f"video_{index}.mp4")
            subtitle_base_path = os.path.join(temp_dir, f"video_{index}")

            # Download and process video
            video_service.download_and_process_video(mirror_url, video_file_path)

            # Download and convert subtitles
            srt_file_path = subtitle_service.download_and_convert_subtitles(mirror_url, subtitle_base_path)

            # Generate blob names
            sanitized_title = self.reddit_service._sanitize_title(post.title)
            blob_name = f"{sanitized_title}.mp4"
            already_processed_blob_name = f"{sanitized_title}.txt"
            srt_blob_name = f"{sanitized_title}.{self.srt_language}.srt"

            # Upload video to inbound container
            self.blob_service.upload_file(self.inbound_container, video_file_path, blob_name)

            # Mark as processed
            self.blob_service.mark_as_processed(self.processed_container, already_processed_blob_name)

            # Upload subtitles if available
            if srt_file_path:
                self.blob_service.upload_file(self.srt_container, srt_file_path, srt_blob_name)
            else:
                logging.warning("Skipping SRT upload — no subtitles found.")
                srt_blob_name = None

            return ProcessingResult(
                title=post.title,
                url=post.url,
                blob_name=blob_name,
                srt_blob_name=srt_blob_name,
                status="success"
            )

        except Exception as e:
            logging.error(f"Error processing post '{post.title}': {e}")
            return ProcessingResult(
                title=post.title,
                url=post.url,
                status="failed",
                error=str(e)
            )