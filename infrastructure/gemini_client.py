"""Cliente centralizado para Google Gemini API usando el SDK oficial `google-genai`."""
import json
import re
import time
from typing import Any

from google import genai
from google.genai import types

from infrastructure.env_config import get_config


class GeminiConfigurationError(RuntimeError):
    """Se lanza cuando falta GEMINI_API_KEY en las variables de entorno."""


class GeminiClient:
    """Adaptador para llamadas de texto y JSON estructurado hacia Gemini."""

    def __init__(self) -> None:
        cfg = get_config()
        if not cfg.gemini_api_key or cfg.gemini_api_key == "tu_clave_gemini_aqui":
            raise GeminiConfigurationError(
                "No se encontró una GEMINI_API_KEY válida. Configura tu clave en el archivo `.env` "
                "(copiando `.env.example` a `.env`) antes de ejecutar el flujo multi-agente."
            )
        self.model_name = cfg.gemini_model
        self.client = genai.Client(api_key=cfg.gemini_api_key)

    def generate_text(self, prompt: str, system_instruction: str = "", temperature: float = 0.1) -> str:
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                config = types.GenerateContentConfig(
                    temperature=temperature,
                    system_instruction=system_instruction or None,
                    thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                )
                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=config,
                )
                return (response.text or "").strip()
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Error al comunicarse con Gemini ({self.model_name}): {last_err}") from last_err

    def generate_json(self, prompt: str, system_instruction: str = "", temperature: float = 0.1) -> Any:
        """Solicita salida JSON estricta a Gemini y la parsea con limpieza defensiva."""
        last_err: Exception | None = None
        for attempt in range(3):
            try:
                config = types.GenerateContentConfig(
                    temperature=temperature,
                    response_mime_type="application/json",
                    system_instruction=system_instruction or None,
                    thinking_config=types.ThinkingConfig(thinking_level="LOW"),
                )
                response = self.client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                    config=config,
                )
                raw = (response.text or "").strip()
                cleaned = self._extract_json_payload(raw)
                return json.loads(cleaned)
            except Exception as exc:
                last_err = exc
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"Gemini no devolvió un JSON válido tras varios intentos: {last_err}") from last_err

    @staticmethod
    def _extract_json_payload(text: str) -> str:
        fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
        if fenced:
            text = fenced.group(1).strip()
        return text

    @staticmethod
    def strip_sql_fences(text: str) -> str:
        fenced = re.search(r"```(?:sql|mysql|postgresql|pgsql)?\s*([\s\S]*?)```", text, flags=re.IGNORECASE)
        if fenced:
            return fenced.group(1).strip()
        return text.strip()
