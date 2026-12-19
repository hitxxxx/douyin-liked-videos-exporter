"""Start the private desktop search window."""

import argparse
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="抖音喜欢搜索")
    parser.add_argument("--store", type=Path, default=Path("data/store.json"))
    parser.add_argument(
        "--profile-dir", type=Path, default=Path("douyin_browser_profile")
    )
    parser.add_argument("--channel", choices=["msedge", "chrome"], default="msedge")
    args = parser.parse_args()
    try:
        import asyncio

        from playwright.async_api import Error

        from douyin_backup.desktop import launch

        try:
            asyncio.run(launch(args))
        except Error as exc:
            raise RuntimeError("浏览器窗口启动失败") from exc
    except (ImportError, OSError, RuntimeError):
        import tkinter.messagebox as dialog

        dialog.showerror(
            "无法启动喜欢搜索",
            "请确认已安装 Edge 和 Playwright，然后用 start_search.bat 重试。",
        )


if __name__ == "__main__":
    main()
