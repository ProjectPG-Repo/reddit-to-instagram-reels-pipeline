from dataclasses import dataclass, field
from typing import List


@dataclass
class ReelUploadConfig:
    access_token: str
    instagram_account_id: str
    video_url: str
    caption: str
    idempotency_key: str | None = field(default=None)

    def missing_fields(self) -> List[str]:
        return [field_name for field_name, value in {
            "access_token": self.access_token,
            "instagram_account_id": self.instagram_account_id,
            "video_url": self.video_url,
        }.items() if not value]  # caption intentionally excluded — fallback always provides a value
