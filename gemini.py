import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import HTTPException, status
from google import genai


ENV_FILE = Path(__file__).resolve().parent / ".env"

DEFAULT_CHAT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_VISION_MODEL = "gemini-3.5-flash-lite"
EMBEDDING_MODEL = "gemini-embedding-2"


class GeminiNotConfigured(Exception):
    pass


def _env(name: str, default: str = "") -> str:
    # Re-read .env each time so edits apply without restarting the server.
    load_dotenv(ENV_FILE, override=True)
    return os.getenv(name, default).strip() or default


def get_client() -> genai.Client:
    api_key = _env("GEMINI_API_KEY")
    if not api_key:
        raise GeminiNotConfigured("Add your GEMINI_API_KEY to the .env file.")
    return genai.Client(api_key=api_key)


def chat_model() -> str:
    return _env("GEMINI_MODEL", DEFAULT_CHAT_MODEL)


def vision_model() -> str:
    return _env("GEMINI_VISION_MODEL", DEFAULT_VISION_MODEL)


def status_code_of(error: Exception) -> int | None:
    # The SDK raises two unrelated error families (models/files vs interactions); both carry an HTTP status.
    for attr in ("status_code", "code"):
        value = getattr(error, attr, None)
        if isinstance(value, int):
            return value
    return None


def friendly_error(error: Exception) -> str:
    if isinstance(error, GeminiNotConfigured):
        return "The assistant isn't set up yet. Add your GEMINI_API_KEY to the .env file."
    code = status_code_of(error)
    text = str(error).lower()
    if code in (401, 403) or (code == 400 and "api key" in text):
        return "The Gemini API key was rejected. Check GEMINI_API_KEY in the .env file."
    if code == 429:
        return "Gemini is getting too many requests right now. Please wait a moment and try again."
    if code == 503:
        return "Gemini is busy right now. Please try again in a moment."
    return "Gemini couldn't process the request. Please try again."


def http_error(error: Exception) -> HTTPException:
    if isinstance(error, GeminiNotConfigured):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, friendly_error(error))
    return HTTPException(status.HTTP_502_BAD_GATEWAY, friendly_error(error))
