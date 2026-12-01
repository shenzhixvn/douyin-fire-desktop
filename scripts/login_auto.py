from __future__ import annotations

import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from playwright.async_api import async_playwright

DOUYIN_URL = "https://www.douyin.com/"
MAX_WAIT_SECONDS = 300
POLL_INTERVAL_SECONDS = 2


async def _opened_login(page) -> None:
    login = page.get_by_text("登录", exact=True)
    if await login.count():
        try:
            await login.first.click(timeout=10_000)
        except Exception:
            pass
    qr_login = page.get_by_text("扫码登录", exact=True)
    if await qr_login.count():
        try:
            await qr_login.first.click(timeout=5_000)
        except Exception:
            pass


async def _is_logged_in(page) -> bool:
    login = page.get_by_text("登录", exact=True)
    if await login.count() and await login.first.is_visible():
        return False
    return True


async def login() -> None:
    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        context = await browser.new_context(locale="zh-CN")
        page = await context.new_page()
        await page.goto(DOUYIN_URL, wait_until="domcontentloaded")
        await _opened_login(page)
        print("请在弹出的浏览器中用抖音 App 扫码登录，检测到登录成功后会自动保存，无需按键。", flush=True)

        waited = 0
        logged_in = False
        while waited < MAX_WAIT_SECONDS:
            await asyncio.sleep(POLL_INTERVAL_SECONDS)
            waited += POLL_INTERVAL_SECONDS
            try:
                if await _is_logged_in(page):
                    logged_in = True
                    break
            except Exception:
                continue

        if not logged_in:
            print("超时未检测到登录成功，未保存凭证。", flush=True)
            await browser.close()
            sys.exit(1)

        await page.goto(DOUYIN_URL, wait_until="domcontentloaded")
        await context.storage_state(path="storage-state.json.tmp")
        await browser.close()
        Path("storage-state.json.tmp").replace("storage-state.json")
        print("登录状态已保存到 storage-state.json", flush=True)


if __name__ == "__main__":
    asyncio.run(login())
