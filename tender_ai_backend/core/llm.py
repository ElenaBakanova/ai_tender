import google.generativeai as genai
from django.conf import settings

genai.configure(api_key=settings.GEMINI_API_KEY)
GEMINI_MODEL_NAME = "gemini-2.5-flash"  # или точное название модели

_model = genai.GenerativeModel(GEMINI_MODEL_NAME)


def call_gemini(messages: list[str]) -> str:
    """
    Простой вызов Gemini: на вход список строк (реплик),
    на выход текст ответа.
    """
    response = _model.generate_content(messages)
    return response.text
