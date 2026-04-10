import os
import asyncio
import logging
import datetime
from dotenv import load_dotenv

import httpx
from playwright.async_api import async_playwright
from PIL import Image, ImageDraw, ImageFont

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("TradingViewBot")

# Load Environment Variables
load_dotenv()
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")
TARGET_URL = os.getenv("TARGET_URL")
HEADLESS = os.getenv("HEADLESS", "true").lower() == "true"
EXECUTABLE_PATH = os.getenv("EXECUTABLE_PATH")

# Constants
INTERVAL_MINUTES = 5
REFRESH_MINUTES = 30
FILE_NAME = "chart.png"

async def add_timestamp_overlay(image_path):
    """Adds a timestamp overlay to the bottom right of the image."""
    try:
        with Image.open(image_path) as img:
            draw = ImageDraw.Draw(img)
            timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            
            # Use default font if custom font is not available
            try:
                font = ImageFont.load_default()
            except Exception:
                font = None

            # Position: bottom right
            text = f"Captured: {timestamp}"
            # getbbox returns (left, top, right, bottom)
            bbox = draw.textbbox((0, 0), text, font=font)
            text_width = bbox[2] - bbox[0]
            text_height = bbox[3] - bbox[1]
            
            margin = 20
            x = img.width - text_width - margin
            y = img.height - text_height - margin
            
            # Add a dark background rectangle for readability
            draw.rectangle([x-5, y-5, x+text_width+5, y+text_height+5], fill="black")
            draw.text((x, y), text, fill="white", font=font)
            
            img.save(image_path)
    except Exception as e:
        logger.error(f"Failed to add timestamp: {e}")

async def send_to_telegram(image_path):
    """Sends the screenshot to Telegram bot."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
    
    for attempt in range(2):  # Retry once if sending fails
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                with open(image_path, "rb") as f:
                    files = {"photo": (FILE_NAME, f, "image/png")}
                    data = {"chat_id": TELEGRAM_CHAT_ID}
                    response = await client.post(url, data=data, files=files)
                    
                if response.status_code == 200:
                    logger.info("Telegram sent successfully.")
                    return True
                else:
                    logger.error(f"Telegram error: {response.status_code} - {response.text}")
        except Exception as e:
            logger.error(f"Attempt {attempt + 1} failed to send to Telegram: {e}")
            if attempt == 0:
                await asyncio.sleep(2)  # Wait before retry
                
    return False

async def main():
    if not all([TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, TARGET_URL]) or "your_bot" in TELEGRAM_BOT_TOKEN:
        logger.error("Invalid or missing environment variables. Please update your .env file with real Telegram credentials.")
        return

    logger.info("Starting TradingView Bot...")
    
    user_data_dir = "./browser_profile"
    async with async_playwright() as p:
        context = await p.chromium.launch_persistent_context(
            user_data_dir,
            executable_path=EXECUTABLE_PATH if EXECUTABLE_PATH else None,
            headless=HEADLESS,
            viewport={"width": 1920, "height": 1080}
        )
        page = context.pages[0] if context.pages else await context.new_page()
        
        logger.info(f"Browser started. Opening URL: {TARGET_URL}")
        
        # Initial Load
        await page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(5)  # Extra buffer for TradingView widgets
        
        last_refresh = datetime.datetime.now()
        
        while True:
            try:
                now = datetime.datetime.now()
                
                # Check if it's time to refresh (every 30 minutes)
                if (now - last_refresh).total_seconds() >= REFRESH_MINUTES * 60:
                    logger.info("Refreshing page...")
                    await page.reload(wait_until="domcontentloaded", timeout=60000)
                    await asyncio.sleep(5)
                    last_refresh = now
                
                # Take screenshot
                logger.info("Capturing screenshot...")
                await page.screenshot(path=FILE_NAME)
                
                # Add timestamp
                await add_timestamp_overlay(FILE_NAME)
                logger.info("Screenshot captured and timestamped.")
                
                # Send to Telegram
                await send_to_telegram(FILE_NAME)
                
                # Wait for next cycle (5 minutes)
                logger.info(f"Waiting {INTERVAL_MINUTES} minutes for next capture...")
                await asyncio.sleep(INTERVAL_MINUTES * 60)
                
            except Exception as e:
                logger.error(f"An error occurred in main loop: {e}")
                # If page or browser crashed, try to recover
                try:
                    if page.is_closed():
                        logger.info("Page closed. Reopening...")
                        page = await context.new_page()
                        await page.goto(TARGET_URL, wait_until="domcontentloaded", timeout=60000)
                except Exception:
                    # If everything is broken, break and let the outer loop restart (if we had one)
                    # For simplicity, we just log and try again in next cycle or re-init browser
                    logger.warning("Recovery attempt failed. Retrying in 1 minute...")
                    await asyncio.sleep(60)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
