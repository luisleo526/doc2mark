"""OCR using an application-owned LangChain vision model."""

from typing import Any, Optional

from doc2mark.ocr.base import OCRConfig
from doc2mark.ocr.openai import OpenAIOCR, VisionAgent, prepare_prompt
from doc2mark.ocr.schema import OCRPage


def _text_message(message):
    """Keep metadata and usage while discarding non-text blocks such as thinking."""
    if isinstance(getattr(message, "content", None), list):
        text = "".join(
            block if isinstance(block, str) else block.get("text", "")
            for block in message.content
            if isinstance(block, str) or isinstance(block, dict) and block.get("type") in {"text", "output_text"}
        )
        return message.model_copy(update={"content": text})
    return message


def _normalize(answer):
    if isinstance(answer, dict) and "raw" in answer:
        return {**answer, "raw": _text_message(answer["raw"])}
    return _text_message(answer)


class _ChatAgent(VisionAgent):
    """Reuse the ordered batch and usage handling with an injected runnable."""

    def __init__(self, model, structured, response_model, concurrency):
        from langchain_core.runnables import RunnableLambda

        self.max_concurrency = concurrency
        self.structured = structured
        self.response_model = response_model
        self._context_pdf_enabled = False
        self._llm = model
        target = model.with_structured_output(response_model or OCRPage, include_raw=True) if structured else model
        self._chain = RunnableLambda(prepare_prompt) | target | RunnableLambda(_normalize)


class ChatModelOCR(OpenAIOCR):
    """Run the existing OCR pipeline with a caller-configured vision chat model.

    The caller owns the model, credentials, token limits, retries and lifecycle.
    Supply a stable, non-secret model_id unique to the deployment and settings
    when sharing caches. Images use standard LangChain base64 content blocks.
    Set OCRConfig(structured=False) for a model without structured output.
    Neighbor-page PDF context is disabled because it needs provider-specific blocks.
    """

    def __init__(self, chat_model: Any, *, model_id: str, config: Optional[OCRConfig] = None):
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError("model_id is required")
        if not callable(getattr(chat_model, "invoke", None)):
            raise TypeError("chat_model must be a LangChain vision runnable")
        if config and config.context_pages:
            raise ValueError("ChatModelOCR accepts images only. Disable context_pages.")
        super().__init__(model=model_id, config=config, temperature=None, max_tokens=None,
                         timeout=None, max_retries=None)
        self._chat_model = chat_model

    @property
    def requires_api_key(self) -> bool:
        return False

    def validate_api_key(self) -> bool:
        return True

    def _ensure_vision_agent(self, structured=False, response_model=None, detail="full"):
        agent = self._vision_agent
        if agent is None or agent.structured != structured or agent.response_model is not response_model:
            agent = _ChatAgent(self._chat_model, structured, response_model, self._max_concurrency())
            self._vision_agent = agent
        return agent
