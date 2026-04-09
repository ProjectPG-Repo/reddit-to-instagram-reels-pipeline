# ClipTastrophe

## Overview
ClipTastrophe is a fully automated serverless content pipeline built with Azure Functions. It scrapes trending clips from Reddit’s `r/LivestreamFail`, processes them into Instagram-ready Reels, generates captions and summaries via Azure OpenAI, applies subtitles and branding with MoviePy, and publishes directly to Instagram Reels through the Instagram Graph API.

![ClipTastrophe architecture](Diagrams/Cliptastrophie_system_diagram.drawio.png)

![ClipTastrophe analytics 1](Diagrams/Cliptastrophie_analytics_1.webp)

![ClipTastrophe analytics 2](Diagrams/Cliptastrophie_analytics_2.webp)

## Architecture
- `Bicep/` contains Azure deployment templates for infrastructure provisioning.
- `Functions/` contains Azure Functions apps:
  - `MirrorScraper/` — timer-triggered Reddit scraper
  - `VideoProcessor/` — blob-triggered video processor
  - `InstagramReelsUploader/` — blob-triggered Instagram publisher
  - `InstagramAccessTokenDetails/` — token/config support

## Pipeline Flow
1. **MirrorScraper**
   - Scrapes trending content from `r/LivestreamFail` using PRAW
   - Downloads clips with `yt-dlp`
   - Stores raw videos in Azure Blob Storage inbound container
   - Marks processed posts to avoid duplicates

2. **VideoProcessor**
   - Triggered by inbound blob uploads
   - Resizes clips and applies overlays with `MoviePy`
   - Generates or downloads subtitles
   - Uses Azure Speech for AI-generated subtitles when enabled
   - Uses OpenAI to create:
     - emoji-enhanced on-screen titles
     - Instagram captions
   - Uploads processed videos to outbound blob storage

3. **InstagramReelsUploader**
   - Triggered by outbound blob uploads
   - Builds the blob video URL
   - Retrieves generated captions
   - Publishes the Reel via Instagram Graph API
   - Uses idempotency tracking to prevent duplicate uploads

## Deployment
- Infrastructure managed with Bicep
- CI/CD intended via GitHub Actions and YAML
- App settings and secure keys are configured through Azure Function App settings and key references

## Features
- Serverless Azure Functions pipeline
- End-to-end automation with zero manual posting
- Reddit scraping with PRAW
- Video editing and formatting using MoviePy
- Subtitle generation and overlay support
- Azure OpenAI caption generation
- Instagram Reels publishing through Graph API
- Blob storage orchestration for inbound/outbound/tracking

## Tech Stack
- Azure Functions
- Bicep
- Python
- PRAW
- MoviePy
- Azure Cognitive Services Speech
- OpenAI Azure SDK
- Instagram Graph API
- GitHub Actions
- Azure Blob Storage

## Results
- Fully automated serverless content pipeline
- Deployed via GitHub Actions CI/CD with Bicep and YAML
- Running cost ~**£7/month** to process ~300 videos
- First month:
  - **381,636 accounts reached**
  - **742,708 views**
  - **47,557 interactions**
  - **12.46% engagement rate** on Instagram

## Folder Structure
- `Bicep/`
  - Azure resources and deployment templates
- `Functions/`
  - `MirrorScraper/`
  - `VideoProcessor/`
  - `InstagramReelsUploader/`
  - `InstagramAccessTokenDetails/`
- `Functions/requirements.txt`
  - Python dependencies

## Notes
- `Functions/VideoProcessor/Models/video_processing_config.py` defines required environment variables and runtime config.
- `Functions/InstagramReelsUploader/Services/instagram_service.py` contains Instagram Graph API upload and polling logic.
- `Functions/MirrorScraper/Services/mirror_scraper_service.py` handles Reddit scraping and inbound blob lifecycle.
