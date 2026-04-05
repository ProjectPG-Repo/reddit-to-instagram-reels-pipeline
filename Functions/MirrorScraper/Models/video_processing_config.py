from dataclasses import dataclass
from typing import Optional


@dataclass
class RedditPost:
    title: str
    url: str
    reddit_url: str
    score: int
    over_18: bool
    media: Optional[dict] = None
    praw_post: Optional[object] = None  # PRAW submission object


@dataclass
class VideoDownloadConfig:
    mirror_url: str
    output_path: str
    temp_dir: str


@dataclass
class ProcessingResult:
    title: str
    url: str
    blob_name: Optional[str] = None
    srt_blob_name: Optional[str] = None
    status: str = "pending"
    error: Optional[str] = None