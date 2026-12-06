"""Compatibility launcher for the supported React interface."""
import webbrowser
from src.utils.config import settings


def run():
    webbrowser.open(settings.api_url)
    print(f"Giao diện NotebookLM Mini: {settings.api_url}")
    print("Khởi chạy backend bằng: python -m uvicorn src.api.api:app --host 127.0.0.1 --port 8000")


if __name__ == '__main__':
    run()
