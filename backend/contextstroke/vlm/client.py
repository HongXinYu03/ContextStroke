"""In-process Qwen3-VL generation, matching Qwen_test/stroke_element_detect.py."""

from __future__ import annotations

import asyncio
import tempfile
import threading
from pathlib import Path

from . import config

_lock = threading.Lock()
_model = None
_processor = None
_loaded_name = ""


class VlmUpstreamError(Exception):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def weights_ready() -> bool:
    return Path(config.model_path()).is_dir()


def model_is_loaded() -> bool:
    return _model is not None


async def list_models() -> list[str]:
    path = Path(config.model_path())
    if not path.is_dir():
        raise VlmUpstreamError(f"找不到模型权重：{path}", 503)
    name = config.model_name() or path.name
    return [name]


async def chat_completion(images: list[bytes], prompt: str) -> dict:
    return await asyncio.to_thread(_generate, images, prompt)


def _generate(images: list[bytes], prompt: str) -> dict:
    if not images:
        raise VlmUpstreamError("没有可发送的图像。", 400)
    _ensure_loaded()
    with tempfile.TemporaryDirectory(prefix="contextstroke-vlm-") as directory:
        paths = []
        for index, blob in enumerate(images):
            file = Path(directory) / f"{index}.png"
            file.write_bytes(blob)
            paths.append(str(file))
        content = [{"type": "image", "image": path} for path in paths]
        content.append({"type": "text", "text": prompt})
        try:
            import torch
        except ImportError as error:
            raise VlmUpstreamError("当前 Python 没有安装 PyTorch。", 503) from error
        with _lock:
            inputs = _processor.apply_chat_template(
                [{"role": "user", "content": content}],
                tokenize=True,
                add_generation_prompt=True,
                return_dict=True,
                return_tensors="pt",
            ).to("cuda:0")
            prompt_tokens = int(inputs["input_ids"].shape[1])
            with torch.inference_mode():
                output_ids = _model.generate(
                    **inputs,
                    max_new_tokens=config.max_tokens(),
                    do_sample=False,
                )
        new_ids = output_ids[:, prompt_tokens:]
        text = _processor.batch_decode(
            new_ids,
            skip_special_tokens=True,
            clean_up_tokenization_spaces=False,
        )[0]
        completion_tokens = int(new_ids.shape[1])
        return {
            "model": _loaded_name,
            "text": text,
            "reasoning": None,
            "usage": {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_tokens": prompt_tokens + completion_tokens,
            },
        }


def _ensure_loaded() -> None:
    global _model, _processor, _loaded_name
    if _model is not None:
        return
    path = Path(config.model_path())
    if not path.is_dir():
        raise VlmUpstreamError(f"找不到模型权重：{path}", 503)
    try:
        import torch
        from transformers import AutoProcessor, Qwen3VLForConditionalGeneration
    except ImportError as error:
        raise VlmUpstreamError("当前 Python 缺少 torch 或 transformers，无法加载 Qwen3-VL。", 503) from error
    if not torch.cuda.is_available():
        raise VlmUpstreamError("当前 Python 未检测到 CUDA。请用跑通过 Qwen_test 的环境启动后端。", 503)
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    with _lock:
        if _model is not None:
            return
        processor = AutoProcessor.from_pretrained(path, local_files_only=True)
        processor.image_processor.size = {
            "shortest_edge": 65536,
            "longest_edge": config.max_pixels(),
        }
        model = Qwen3VLForConditionalGeneration.from_pretrained(
            path,
            dtype=dtype,
            device_map={"": 0},
            attn_implementation="sdpa",
            local_files_only=True,
        ).eval()
        _processor = processor
        _model = model
        _loaded_name = config.model_name() or path.name
