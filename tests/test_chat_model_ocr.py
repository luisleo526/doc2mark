"""Model injection must work without credentials or an OpenAI client."""

from io import BytesIO

import pytest
from PIL import Image

pytest.importorskip("langchain_core")
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from doc2mark import UnifiedDocumentLoader
from doc2mark.ocr import ChatModelOCR, OCRConfig, OCRPage, RawExtraction
from doc2mark.ocr.cache import ocr_settings_identity


def png():
    data = BytesIO()
    Image.new("RGB", (50, 36), "white").save(data, format="PNG")
    return data.getvalue()


def answer(request):
    image = request.to_messages()[-1].content[0]
    assert image["type"] == "image" and image["mime_type"] == "image/png"
    return AIMessage(
        content=[{"type": "thinking", "thinking": "internal"}, {"type": "text", "text": "Test 8472"}],
        usage_metadata={"input_tokens": 6, "output_tokens": 3, "total_tokens": 9},
    )


def test_plain_vision_without_provider_credentials(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-used")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://unused.invalid")
    monkeypatch.setattr("doc2mark.ocr.openai.LANGCHAIN_AVAILABLE", False)
    ocr = ChatModelOCR(RunnableLambda(answer), model_id="custom/vision", config=OCRConfig(structured=False))
    assert not ocr.requires_api_key and ocr.api_key is None and ocr.base_url is None
    loader = UnifiedDocumentLoader(ocr_provider=ocr, judge="none")
    a, b = loader.ocr.batch_process_images([png(), png()])
    assert [a.text, b.text] == ["Test 8472", "Test 8472"]
    assert a.metadata["token_usage"]["total_tokens"] == 9
    assert "must-not-be-used" not in str(ocr_settings_identity(ocr))
    other = ChatModelOCR(RunnableLambda(answer), model_id="custom/other", config=OCRConfig(structured=False))
    assert ocr_settings_identity(ocr) != ocr_settings_identity(other)


@pytest.mark.parametrize("empty", [False, True])
def test_schema_and_recovery_keep_the_same_model_and_usage(empty):
    class Model(RunnableLambda):
        def with_structured_output(self, schema, *, include_raw):
            assert schema is OCRPage and include_raw
            page = OCRPage(raw=RawExtraction(text="" if empty else "Test 8472"))
            return RunnableLambda(lambda x: {"parsed": page, "raw": answer(x), "parsing_error": None})

    ocr = ChatModelOCR(Model(answer), model_id="custom/vision")
    result, = ocr.batch_process_images([png()])
    assert "8472" in result.text
    assert result.metadata["token_usage"]["total_tokens"] == (18 if empty else 9)


def test_invalid_model_or_unsupported_context_rejected():
    with pytest.raises(TypeError):
        ChatModelOCR(None, model_id="invalid")
    with pytest.raises(ValueError):
        ChatModelOCR(RunnableLambda(answer), model_id=" ")
    with pytest.raises(ValueError, match="context_pages"):
        ChatModelOCR(RunnableLambda(answer), model_id="vision", config=OCRConfig(context_pages=2))
