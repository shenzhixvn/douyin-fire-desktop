"""扫码登录：打开浏览器轮询登录态，成功后保存 storage-state.json。

被桌面面板（进程内调用）与命令行脚本 scripts/login_auto.py 共用。
"""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path

from playwright.async_api import async_playwright

LOGGER = logging.getLogger("douyin_sender")

DOUYIN_URL = "https://www.douyin.com/"
TIMEOUT_SECONDS = 180
POLL_INTERVAL = 2


def _state_path() -> Path:
    """登录态文件路径：优先环境变量（面板已固定为产物目录绝对路径），兜底项目根。"""
    env = os.getenv("DOUYIN_STORAGE_STATE")
    if env:
        return Path(env).expanduser()
    return Path(__file__).resolve().parents[1] / "storage-state.json"


async def _open_login(page) -> None:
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


async def _login_button_visible(page) -> bool:
    """未登录登录按钮是否可见。元素不存在时返回 False，但不代表已登录。"""
    login = page.get_by_text("登录", exact=True)
    if not await login.count():
        return False
    try:
        return await login.first.is_visible()
    except Exception:
        return False


async def _douyin_cookie_count(context) -> int:
    """上下文里落在 douyin.com 域的 cookie 条数（用于校验是否真正持有会话）。"""
    try:
        cookies = await context.cookies("https://www.douyin.com/")
        return sum(1 for c in cookies if "douyin.com" in (c.get("domain") or ""))
    except Exception:
        return 0


async def login() -> None:
    state_path = _state_path()
    context_args: dict = {"locale": "zh-CN"}
    if state_path.is_file():
        # 先延续已有会话，避免每次都从干净上下文开始。
        context_args["storage_state"] = str(state_path)

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=False)
        context = await browser.new_context(**context_args)
        page = await context.new_page()
        await page.goto(DOUYIN_URL, wait_until="domcontentloaded")
        await _open_login(page)

        waited = 0
        logged_in = False
        while waited < TIMEOUT_SECONDS:
            await asyncio.sleep(POLL_INTERVAL)
            waited += POLL_INTERVAL
            # 登录按钮仍可见 -> 未登录，继续等待；按钮不存在不能直接判定成功。
            if await _login_button_visible(page):
                continue
            # 按钮不可见时，再要求上下文已持有抖音会话 cookie，避免把未登录页误判为已登录。
            if await _douyin_cookie_count(context) > 0:
                logged_in = True
                break

        if not logged_in:
            await browser.close()
            raise RuntimeError("登录超时：未检测到扫码成功，请重新运行。")

        await page.goto(DOUYIN_URL, wait_until="domcontentloaded")
        if await _login_button_visible(page):
            await browser.close()
            raise RuntimeError("未检测到登录成功，请重新扫码。")

        cookie_count = await _douyin_cookie_count(context)
        if cookie_count == 0:
            await browser.close()
            raise RuntimeError("未检测到抖音登录凭证，登录态未保存，请重新扫码。")

        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(".json.tmp")
        await context.storage_state(path=str(tmp))
        await browser.close()
        tmp.replace(state_path)
        LOGGER.info("登录态已保存：%s（抖音域 cookie %d 条）", state_path, cookie_count)
