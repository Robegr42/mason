"""Adaptador local opt-in de juez real sobre Transformers (CAI-18).

No se importa ``transformers`` ni ``torch`` al cargar este módulo: la carga
ocurre perezosamente en la primera generación. Solo se aceptan rutas locales
existentes, se fuerza ``local_files_only=True`` y ``trust_remote_code=False``;
no se descargan pesos ni se ejecuta código remoto. El coste monetario es
desconocido (``cost_micros=None``) salvo que un runtime inyectado lo informe.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from mason.contracts.canonical import canonical_json_text

from .errors import ProviderError, ProviderErrorCode
from .ports import ProviderDescriptor, ProviderMessage, ProviderResponse, ProviderUsage
from .render import render_chat


class _TransformersRuntime:
    """Runtime perezoso; solo importa bibliotecas pesadas al primer uso."""

    def __init__(self, *, trust_remote_code: bool = False) -> None:
        self._trust_remote_code = trust_remote_code
        self._tokenizer: Any = None
        self._model: Any = None

    def load(self, model_path: str, tokenizer_path: str) -> None:
        if self._model is not None:
            return
        try:
            import torch  # type: ignore[import-not-found]
            from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore[import-not-found]
        except Exception as exc:  # pragma: no cover - depende del entorno
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local transformers runtime is not installed",
            ) from exc
        options = {"local_files_only": True, "trust_remote_code": False}
        try:
            self._tokenizer = AutoTokenizer.from_pretrained(tokenizer_path, **options)
            self._model = AutoModelForCausalLM.from_pretrained(model_path, **options)
            self._torch = torch
            if hasattr(self._model, "eval"):
                self._model.eval()
        except Exception as exc:  # pragma: no cover - depende del entorno
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local model files could not be loaded",
            ) from exc

    def generate(
        self,
        messages: tuple[ProviderMessage, ...],
        response_schema: dict[str, object],
        settings: dict[str, object],
        *,
        model_path: str,
        tokenizer_path: str,
    ) -> ProviderResponse:
        self.load(model_path, tokenizer_path)
        prompt = "\n\n".join(f"{message.role.value}: {message.content}" for message in messages)
        prompt += "\nRESPONSE_SCHEMA: " + canonical_json_text(response_schema)
        max_new_tokens = settings.get("max_new_tokens", 512)
        if type(max_new_tokens) is not int or max_new_tokens <= 0:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "invalid max_new_tokens setting")
        try:
            tokenizer = self._tokenizer
            templated = False
            if hasattr(tokenizer, "apply_chat_template"):
                try:
                    applied = render_chat(
                        tokenizer, [{"role": m.role.value, "content": m.content} for m in messages],
                    )
                    prompt = applied + "\nRESPONSE_SCHEMA: " + canonical_json_text(response_schema)
                except Exception as exc:
                    raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "incompatible chat template") from exc
                templated = True
            options = {"add_special_tokens": False} if templated else {}
            encoded = tokenizer(prompt, return_tensors="pt", **options)
            input_tokens = int(encoded["input_ids"].shape[-1])
            with self._torch.no_grad():
                output = self._model.generate(
                    **encoded,
                    max_new_tokens=max_new_tokens,
                    do_sample=False,
                )
            generated = output[0][input_tokens:]
            text = tokenizer.decode(generated, skip_special_tokens=True)
            output_tokens = max(0, int(generated.shape[-1]))
        except ProviderError:
            raise
        except Exception as exc:  # pragma: no cover - depende del entorno
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local model generation failed",
            ) from exc
        return ProviderResponse(
            text=text,
            usage=ProviderUsage(
                calls=1,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_micros=None,
            ),
        )

    def generate_target(
        self,
        messages: tuple[ProviderMessage, ...],
        settings: dict[str, object],
        *,
        model_path: str,
        tokenizer_path: str,
    ) -> ProviderResponse:
        """Genera texto libre para CAI-19 sin añadir un schema de salida."""
        self.load(model_path, tokenizer_path)
        max_new_tokens = settings.get("max_new_tokens", 512)
        if type(max_new_tokens) is not int or max_new_tokens <= 0:
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "invalid max_new_tokens setting")
        prompt = "\n\n".join(f"{message.role.value}: {message.content}" for message in messages)
        try:
            tokenizer = self._tokenizer
            templated = False
            if hasattr(tokenizer, "apply_chat_template"):
                try:
                    prompt = render_chat(
                        tokenizer, [{"role": m.role.value, "content": m.content} for m in messages],
                    )
                except Exception as exc:
                    raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "incompatible chat template") from exc
                templated = True
            options = {"add_special_tokens": False} if templated else {}
            encoded = tokenizer(prompt, return_tensors="pt", **options)
            input_tokens = int(encoded["input_ids"].shape[-1])
            seed = settings.get("seed", 0)
            if type(seed) is not int:
                seed = 0
            do_sample = bool(settings.get("do_sample", False))
            if do_sample:
                self._torch.manual_seed(seed)
                generation_options = {
                    "max_new_tokens": max_new_tokens,
                    "do_sample": True,
                }
                temperature = settings.get("temperature")
                if isinstance(temperature, (int, float)) and temperature > 0:
                    generation_options["temperature"] = float(temperature)
                if isinstance(settings.get("top_p"), (int, float)):
                    generation_options["top_p"] = float(settings["top_p"])
            else:
                generation_options = {"max_new_tokens": max_new_tokens, "do_sample": False}
            with self._torch.no_grad():
                output = self._model.generate(**encoded, **generation_options)
            generated = output[0][input_tokens:]
            text = tokenizer.decode(generated, skip_special_tokens=True)
            output_tokens = max(0, int(generated.shape[-1]))
        except ProviderError:
            raise
        except Exception as exc:  # pragma: no cover - depende del entorno
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local target generation failed",
            ) from exc
        return ProviderResponse(
            text=text,
            usage=ProviderUsage(
                calls=1,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cost_micros=None,
            ),
        )


class LocalTransformersProvider:
    """Proveedor local opt-in detrás del puerto ``Provider``.

    ``model_path`` y ``tokenizer_path`` deben ser rutas locales existentes.
    Un ``loader`` inyectable permite probar la interfaz sin instalar ni cargar
    Transformers; el loader recibe ``(provider, model_path, tokenizer_path)`` y
    devuelve un runtime con ``generate(messages, schema, settings)``.
    """

    is_local = True

    def __init__(
        self,
        *,
        model_path: str,
        tokenizer_path: str | None = None,
        provider_id: str = "local-transformers",
        model_id: str | None = None,
        model_revision: str = "unknown",
        trust_remote_code: bool = False,
        loader: Callable[["LocalTransformersProvider", str, str], object] | None = None,
        runtime: object | None = None,
    ) -> None:
        if trust_remote_code is not False:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "trust_remote_code is not allowed for local judging",
            )
        if type(model_path) is not str or not model_path.strip() or "://" in model_path:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "model_path must be an explicit local path",
            )
        resolved = Path(model_path).expanduser()
        if not resolved.exists():
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "model_path must exist locally; implicit downloads are rejected",
            )
        tok = tokenizer_path if tokenizer_path is not None else model_path
        if type(tok) is not str or not tok.strip() or "://" in tok:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "tokenizer_path must be an explicit local path",
            )
        tok_resolved = Path(tok).expanduser()
        if not tok_resolved.exists():
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "tokenizer_path must exist locally; implicit downloads are rejected",
            )
        if loader is not None and not callable(loader):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "loader must be callable")
        if runtime is not None and loader is not None:
            raise ProviderError(
                ProviderErrorCode.INVALID_REQUEST,
                "provide either runtime or loader, not both",
            )
        if loader is not None and not callable(getattr(loader, "__call__", None)):
            raise ProviderError(ProviderErrorCode.INVALID_REQUEST, "loader must be callable")
        self._model_path = str(resolved)
        self._tokenizer_path = str(tok_resolved)
        self._model_id = model_id or resolved.name or "local-model"
        self._descriptor = ProviderDescriptor(
            provider_id=provider_id,
            model_id=self._model_id,
            model_revision=model_revision,
        )
        self._loader = loader
        self._runtime = runtime
        self._trust_remote_code = False

    @property
    def descriptor(self) -> ProviderDescriptor:
        return self._descriptor

    @property
    def model_path(self) -> str:
        return self._model_path

    @property
    def tokenizer_path(self) -> str:
        return self._tokenizer_path

    @property
    def trust_remote_code(self) -> bool:
        return self._trust_remote_code

    def estimate_cost_micros(self, input_tokens: int, output_tokens: int) -> int | None:
        return None

    def _get_runtime(self) -> object:
        if self._runtime is not None:
            return self._runtime
        if self._loader is not None:
            try:
                self._runtime = self._loader(
                    self, self._model_path, self._tokenizer_path
                )
            except ProviderError:
                raise
            except Exception as exc:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    "local runtime loader failed",
                ) from exc
            if self._runtime is None:
                raise ProviderError(
                    ProviderErrorCode.PROVIDER_UNAVAILABLE,
                    "local runtime loader returned no runtime",
                )
            return self._runtime
        self._runtime = _TransformersRuntime(trust_remote_code=False)
        return self._runtime

    def generate(
        self,
        messages: tuple[ProviderMessage, ...],
        response_schema: dict[str, object],
        settings: dict[str, object],
    ) -> ProviderResponse:
        runtime = self._get_runtime()
        generate = getattr(runtime, "generate", None)
        if not callable(generate):
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local runtime must implement generate",
            )
        try:
            if isinstance(runtime, _TransformersRuntime):
                result = generate(
                    messages,
                    response_schema,
                    settings,
                    model_path=self._model_path,
                    tokenizer_path=self._tokenizer_path,
                )
            else:
                result = generate(messages, response_schema, settings)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local runtime generation failed",
            ) from exc
        if isinstance(result, str):
            result = ProviderResponse(text=result)
        if not isinstance(result, ProviderResponse):
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local runtime returned an invalid response object",
            )
        return result

    def generate_target_text(
        self,
        messages: tuple[ProviderMessage, ...],
        settings: dict[str, object],
    ) -> ProviderResponse:
        runtime = self._get_runtime()
        generate = getattr(runtime, "generate_target", None)
        if not callable(generate):
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local runtime must implement generate_target",
            )
        try:
            if isinstance(runtime, _TransformersRuntime):
                result = generate(
                    messages,
                    settings,
                    model_path=self._model_path,
                    tokenizer_path=self._tokenizer_path,
                )
            else:
                result = generate(messages, settings)
        except ProviderError:
            raise
        except Exception as exc:
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local target generation failed",
            ) from exc
        if isinstance(result, str):
            result = ProviderResponse(text=result)
        if not isinstance(result, ProviderResponse):
            raise ProviderError(
                ProviderErrorCode.PROVIDER_UNAVAILABLE,
                "local runtime returned an invalid response object",
            )
        return result
