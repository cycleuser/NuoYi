"""Tests for the optional GOT-OCR 2.0 engine."""

from __future__ import annotations

import pytest


def test_got_ocr_is_registered():
    from nuoyi import GOTOCRConverter
    from nuoyi.converter import ENGINE_INFO, SUPPORTED_ENGINES
    from nuoyi.utils import SUPPORTED_ENGINES as API_SUPPORTED_ENGINES

    assert GOTOCRConverter.__name__ == "GOTOCRConverter"
    assert "got-ocr" in SUPPORTED_ENGINES
    assert "got-ocr" in API_SUPPORTED_ENGINES
    assert ENGINE_INFO["got-ocr"]["type"] == "local"


def test_got_ocr_converter_does_not_load_model_on_construction():
    from nuoyi.converter import GOTOCRConverter

    converter = GOTOCRConverter(device="cpu")

    assert converter._model is None
    assert converter._processor is None


def test_get_converter_routes_got_ocr(monkeypatch):
    from nuoyi import converter as converter_module

    instances = []

    class FakeGOTOCRConverter:
        @staticmethod
        def is_available():
            return True

        def __init__(self, *, device, page_range):
            self.device = device
            self.page_range = page_range
            instances.append(self)

    monkeypatch.setattr(converter_module, "GOTOCRConverter", FakeGOTOCRConverter)

    result = converter_module.get_converter(
        engine="got-ocr",
        page_range="1-2",
        device="cpu",
    )

    assert len(instances) == 1
    assert result is instances[0]
    assert result.device == "cpu"
    assert result.page_range == "1-2"


def test_got_ocr_page_range_is_zero_based_and_inclusive():
    from nuoyi.converter import GOTOCRConverter

    assert GOTOCRConverter._parse_page_range("0-2,4", 5) == [0, 1, 2, 4]
    assert GOTOCRConverter._parse_page_range(None, 3) == [0, 1, 2]
    assert GOTOCRConverter._parse_page_range("2,0,2", 3) == [0, 2]


@pytest.mark.parametrize("page_range", ["-1", "3", "2-1", "0-", "0,,1"])
def test_got_ocr_rejects_invalid_page_ranges(page_range):
    from nuoyi.converter import GOTOCRConverter

    with pytest.raises(ValueError):
        GOTOCRConverter._parse_page_range(page_range, 3)


def test_got_ocr_renders_only_selected_pdf_pages(tmp_path, monkeypatch):
    import fitz

    from nuoyi.converter import GOTOCRConverter

    pdf_path = tmp_path / "pages.pdf"
    document = fitz.open()
    for page_number in range(3):
        page = document.new_page()
        page.insert_text((72, 72), f"Page {page_number}")
    document.save(pdf_path)
    document.close()

    converter = GOTOCRConverter.__new__(GOTOCRConverter)
    converter.page_range = "1"
    converter.dpi = 72
    monkeypatch.setattr(converter, "_load", lambda: None)
    rendered_images = []
    monkeypatch.setattr(
        converter,
        "_ocr_image",
        lambda image: rendered_images.append(image) or f"recognized {len(rendered_images)}",
    )

    text, images = converter.convert_file(pdf_path)

    assert text == "recognized 1"
    assert images == {}
    assert len(rendered_images) == 1
    assert rendered_images[0].mode == "RGB"


def test_got_ocr_image_inference_uses_formatted_transformers_api():
    from nuoyi.converter import GOTOCRConverter

    class FakeInputIds:
        shape = (1, 2)

    class FakeBatch(dict):
        def to(self, device):
            self.device = device
            return self

    class FakeGenerated:
        def __getitem__(self, key):
            assert key[0] == 0
            assert key[1].start == 2
            return [42, 43]

    class FakeProcessor:
        tokenizer = object()

        def __init__(self):
            self.options = None
            self.decoded = None

        def __call__(self, image, **options):
            self.options = options
            return FakeBatch(input_ids=FakeInputIds())

        def decode(self, token_ids, *, skip_special_tokens):
            self.decoded = (token_ids, skip_special_tokens)
            return "recognized text"

    class FakeModel:
        def __init__(self):
            self.options = None

        def generate(self, **options):
            self.options = options
            return FakeGenerated()

    converter = GOTOCRConverter.__new__(GOTOCRConverter)
    converter.device = "cpu"
    converter.formatted = True
    converter.crop_to_patches = True
    converter.max_patches = 2
    converter.max_new_tokens = 128
    converter._processor = FakeProcessor()
    converter._model = FakeModel()

    assert converter._ocr_image(object()) == "recognized text"
    assert converter._processor.options == {
        "return_tensors": "pt",
        "format": True,
        "crop_to_patches": True,
        "max_patches": 2,
    }
    assert converter._processor.decoded == ([42, 43], True)
    assert converter._model.options["do_sample"] is False
    assert converter._model.options["max_new_tokens"] == 128
    assert converter._model.options["stop_strings"] == "<|im_end|>"


def test_api_routes_got_ocr_and_caches_converter(tmp_path, monkeypatch):
    from nuoyi import api as api_module
    from nuoyi import converter as converter_module

    instances = []

    class FakeGOTOCRConverter:
        def __init__(self, *, page_range, device):
            self.page_range = page_range
            self.device = device
            instances.append(self)

        @staticmethod
        def is_available():
            return True

        def convert_file(self, pdf_path):
            return "# GOT-OCR result", {}

        def cleanup(self):
            pass

    monkeypatch.setattr(converter_module, "GOTOCRConverter", FakeGOTOCRConverter)
    monkeypatch.setattr(api_module, "_converter_cache", {})
    source = tmp_path / "source.pdf"
    source.write_bytes(b"test PDF placeholder")
    output = tmp_path / "result.md"

    result = api_module.convert_file(
        source,
        output_path=output,
        engine="got-ocr",
        page_range="0",
        device="cpu",
    )

    assert result.success is True
    assert result.data["engine"] == "got-ocr"
    assert result.data["markdown"] == "# GOT-OCR result"
    assert output.read_text(encoding="utf-8") == "# GOT-OCR result"
    assert len(instances) == 1
    assert instances[0].page_range == "0"
    assert instances[0].device == "cpu"
    assert len(api_module._converter_cache) == 1
