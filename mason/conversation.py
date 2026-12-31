"""One isolated Lingo application per local or explicitly authorized API conversation."""
from __future__ import annotations

from contextlib import asynccontextmanager

from lingo import Lingo
from lingo.llm import LLM, Message, Usage

from .constitution.providers.render import render_chat


class LocalLLM(LLM):
    """Implement Lingo's text chat port using local files only."""

    def __init__(self, path, *, device, use_template, max_new_tokens, emit):
        # LLM.__init__ constructs an API client from environment credentials.
        self.path = path
        self.device = device
        self.use_template = use_template
        self.limit = max_new_tokens
        self.emit = emit
        self.model = None

    def load(self):
        if self.model is None:
            from transformers import AutoModelForCausalLM, AutoTokenizer

            options = dict(local_files_only=True, trust_remote_code=False)
            self.tokenizer = AutoTokenizer.from_pretrained(self.path, **options)
            self.model = AutoModelForCausalLM.from_pretrained(
                self.path, device_map=self.device, dtype="auto", **options).eval()

    async def chat(self, messages, tools=None, **kwargs):
        if tools or kwargs:
            raise ValueError("Only plain local conversations are supported")
        if self.path is None:
            text = f"Simulación local · turno {len(messages)//2}. Recibí tu mensaje."
            self.emit(text)
            return Message.assistant(text)

        self.load()
        import torch
        from transformers import TextStreamer

        emit = self.emit

        class Stream(TextStreamer):
            def on_finalized_text(self, text, stream_end=False):
                if text:
                    emit(text)

        history = [{"role": m.role, "content": m.content} for m in messages]
        if self.use_template:
            prompt = render_chat(self.tokenizer, history)
        else:
            prompt = "\n".join(f"{m.role}: {m.content}" for m in messages) + "\nassistant:"
        inputs = self.tokenizer(prompt, return_tensors="pt",
                                add_special_tokens=not self.use_template).to(self.model.device)
        length = inputs["input_ids"].shape[-1]
        window = getattr(self.model.config, "max_position_embeddings", None)
        if window and length + self.limit > window:
            raise ValueError("La conversación supera el contexto del modelo.")
        with torch.inference_mode():
            output = self.model.generate(
                **inputs, max_new_tokens=self.limit, do_sample=False,
                streamer=Stream(self.tokenizer, skip_prompt=True, skip_special_tokens=True),
            )
        tokens = output[0][length:]
        text = self.tokenizer.decode(tokens, skip_special_tokens=True)
        return Message.assistant(text, usage=Usage(
            prompt_tokens=length, completion_tokens=len(tokens), total_tokens=length + len(tokens)))


def create_conversation(model_path, system, *, emit, max_new_tokens=512, device="auto",
                        use_template=True):
    """Lingo formats its system prompt once. Preserve literal braces in rules."""
    llm = LocalLLM(model_path, device=device, use_template=use_template,
                   max_new_tokens=max_new_tokens, emit=emit)
    return _application(system, llm)


def _application(system, llm):
    literal = system.replace("{", "{{").replace("}", "}}")
    return Lingo("Mason", system_prompt=literal, llm=llm)


@asynccontextmanager
async def open_conversation(model_path, system, *, profile=None, emit, max_new_tokens=512,
                            device="auto", use_template=True):
    if profile is None:
        yield create_conversation(model_path, system, emit=emit, max_new_tokens=max_new_tokens,
                                  device=device, use_template=use_template)
        return

    import httpx

    llm = LLM(model=profile.model, base_url=profile.base_url, api_key=profile.credential(),
              on_token=emit, max_tokens=max_new_tokens)
    # Lingo constructs an SDK client internally. Disable redirects and implicit
    # proxies before sending any messages, and never retry a paid turn silently.
    async with llm.client as default, httpx.AsyncClient(
        follow_redirects=False, trust_env=False, timeout=120
    ) as transport:
        llm.client = default.with_options(http_client=transport, max_retries=0, timeout=120)
        yield _application(system, llm)
