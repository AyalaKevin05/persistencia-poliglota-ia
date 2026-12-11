"""Cliente centralizado para Google Gemini API con respaldo multi-modelo automático (Failover de Cuota)."""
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
    """Adaptador resiliente para llamadas de texto y JSON estructurado hacia Gemini.

    Incluye rotación automática de modelos (`FALLBACK_MODELS`) cuando el plan gratuito
    de Google AI Studio alcanza el límite diario o por minuto (`429 RESOURCE_EXHAUSTED`)
    de un modelo específico.
    """

    FALLBACK_MODELS = [
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
    ]
    _exhausted_models: set[str] = set()

    def __init__(self) -> None:
        cfg = get_config()
        if not cfg.gemini_api_key or cfg.gemini_api_key == "tu_clave_gemini_aqui":
            raise GeminiConfigurationError(
                "No se encontró una GEMINI_API_KEY válida. Configura tu clave en el archivo `.env` "
                "(copiando `.env.example` a `.env`) antes de ejecutar el flujo multi-agente."
            )
        self.preferred_model = cfg.gemini_model
        self.model_name = self._pick_initial_model(cfg.gemini_model)
        self.client = genai.Client(
            api_key=cfg.gemini_api_key,
            http_options=types.HttpOptions(
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    @classmethod
    def _pick_initial_model(cls, configured: str) -> str:
        chain = [configured] + [m for m in cls.FALLBACK_MODELS if m != configured]
        for m in chain:
            if m not in cls._exhausted_models:
                return m
        cls._exhausted_models.clear()
        return configured

    def _candidate_chain(self) -> list[str]:
        full = [self.preferred_model] + [m for m in self.FALLBACK_MODELS if m != self.preferred_model]
        active = [m for m in full if m not in self._exhausted_models]
        return active if active else full

    def _call_with_failover(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float,
        json_mode: bool,
    ) -> str:
        last_err: Exception | None = None
        for model in self._candidate_chain():
            for use_thinking in (True, False):
                try:
                    cfg_kwargs: dict[str, Any] = {
                        "temperature": temperature,
                        "system_instruction": system_instruction or None,
                    }
                    if json_mode:
                        cfg_kwargs["response_mime_type"] = "application/json"
                    if use_thinking and "3.8" in model:
                        cfg_kwargs["thinking_config"] = types.ThinkingConfig(thinking_level="LOW")

                    response = self.client.models.generate_content(
                        model=model,
                        contents=prompt,
                        config=types.GenerateContentConfig(**cfg_kwargs),
                    )
                    self.model_name = model
                    return (response.text or "").strip()
                except Exception as exc:
                    last_err = exc
                    msg = str(exc)
                    if use_thinking and ("thinking" in msg.lower() or "400" in msg):
                        continue
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg or "404" in msg or "NOT_FOUND" in msg:
                        self._exhausted_models.add(model)
                        break
                    time.sleep(1.0)
                    break

        raise RuntimeError(f"Error al comunicarse con los modelos Gemini disponibles: {last_err}") from last_err

    def generate_text(self, prompt: str, system_instruction: str = "", temperature: float = 0.1) -> str:
        return self._call_with_failover(
            prompt=prompt,
            system_instruction=system_instruction,
            temperature=temperature,
            json_mode=False,
        )

    def generate_json(self, prompt: str, system_instruction: str = "", temperature: float = 0.1) -> Any:
        """Solicita salida JSON estricta a Gemini con failover multi-modelo y limpieza defensiva."""
        last_err: Exception | None = None
        for attempt in range(2):
            try:
                raw = self._call_with_failover(
                    prompt=prompt,
                    system_instruction=system_instruction,
                    temperature=temperature,
                    json_mode=True,
                )
                cleaned = self._extract_json_payload(raw)
                return json.loads(cleaned)
            except Exception as exc:
                last_err = exc
                time.sleep(0.8 * (attempt + 1))
        raise RuntimeError(f"Gemini no devolvió un JSON válido: {last_err}") from last_err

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
