import logging
import azure.functions as func

from .Services.mirror_scraper_service import MirrorScraperService


def main(MirrorScraperTimer: func.TimerRequest) -> None:
    try:
        scraper_service = MirrorScraperService()
        results = scraper_service.run_scraping_cycle()

        # Log completion
        success_count = sum(1 for r in results if r.status == "success")
        logging.info(f"Mirror scraping cycle completed. Processed {len(results)} posts, {success_count} successful.")

    except Exception as e:
        logging.error(f"Mirror scraping cycle failed: {e}")
        raise