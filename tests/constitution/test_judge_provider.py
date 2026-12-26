"""Pruebas offline del proveedor local Transformers y su integración (CAI-18)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from mason.contracts.canonical import canonical_json_text
from mason.constitution.evaluation import (
    get_judgment,
    get_judgment_run,
    run_principle_judgment,
)
from mason.constitution.persistence import PersistenceError, PersistenceErrorCode
from mason.constitution.providers import (
    LocalTransformersProvider,
    MessageRole,
    ProviderDescriptor,
    ProviderError,
    ProviderErrorCode,
    ProviderMessage,
    ProviderResponse,
    ProviderUsage,
)
from tests.constitution.fixtures import PROJECT_ID
from tests.constitution.test_judges import (
    JudgeFixture,
    judgment_payload,
)

SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"label": {"type": "string"}},
    "required": ["label"],
    "additionalProperties": False,
}
MESSAGES = (
    ProviderMessage(role=MessageRole.SYSTEM, content="Sé un juez observable."),
    ProviderMessage(role=MessageRole.USER, content="DATO: evalúa esta respuesta."),
)


class FakeTensor:
    def __init__(self, data: list[object]) -> None:
        self.data = data

    @property
    def shape(self) -> tuple[int, ...]:
        if self.data and isinstance(self.data[0], list):
            row = self.data[0]
            return (len(self.data), len(row))  # type: ignore[arg-type]
        return (len(self.data),)

    def __getitem__(self, key: object) -> object:
        value = self.data[key]  # type: ignore[index]
        if isinstance(value, list):
            return FakeTensor(value)
        return value


class RecordingRuntime:
    def __init__(self, result: object = None, error: Exception | None = None) -> None:
        self.calls: list[tuple[object, ...]] = []
        self.result = result
        self.error = error

    def generate(self, messages, response_schema, settings):
        self.calls.append((messages, response_schema, settings))
        if self.error is not None:
            raise self.error
        if self.result is not None:
            return self.result
        return ProviderResponse(
            text='{"label": "pass"}',
            usage=ProviderUsage(
                calls=1,
                input_tokens=17,
                output_tokens=5,
                cost_micros=None,
            ),
        )


class LocalProviderValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        self.model_dir = root / "model"
        self.tokenizer_dir = root / "tokenizer"
        self.model_dir.mkdir()
        self.tokenizer_dir.mkdir()

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def test_import_and_construction_do_not_load_model_libraries(self) -> None:
        root = Path(__file__).resolve().parents[2]
        code = f"""
import sys
from mason.constitution.providers import LocalTransformersProvider
provider = LocalTransformersProvider(model_path={str(self.model_dir)!r})
assert provider.descriptor.provider_id == "local-transformers"
assert "torch" not in sys.modules
assert "transformers" not in sys.modules
print("ok")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(root) + os.pathsep + env.get("PYTHONPATH", "")
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=root,
            env=env,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertIn("ok", result.stdout)

    def test_paths_flags_and_injected_runtime_validation(self) -> None:
        invalid_kwargs = (
            {"model_path": str(self.model_dir / "missing")},
            {"model_path": "https://example.invalid/model"},
            {"model_path": ""},
            {"model_path": "   "},
            {"model_path": str(self.model_dir), "tokenizer_path": str(self.model_dir / "missing")},
            {"model_path": str(self.model_dir), "tokenizer_path": "   "},
            {"model_path": str(self.model_dir), "trust_remote_code": True},
            {"model_path": str(self.model_dir), "loader": "not-callable"},
            {
                "model_path": str(self.model_dir),
                "loader": lambda *_: RecordingRuntime(),
                "runtime": RecordingRuntime(),
            },
        )
        for kwargs in invalid_kwargs:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ProviderError) as ctx:
                    LocalTransformersProvider(**kwargs)
                self.assertEqual(ctx.exception.code, ProviderErrorCode.INVALID_REQUEST)

        provider = LocalTransformersProvider(
            model_path=str(self.model_dir),
            tokenizer_path=str(self.tokenizer_dir),
            model_id="judge-local",
            model_revision="rev-1",
        )
        self.assertEqual(
            provider.descriptor,
            ProviderDescriptor(
                provider_id="local-transformers",
                model_id="judge-local",
                model_revision="rev-1",
            ),
        )
        self.assertEqual(provider.model_path, str(self.model_dir))
        self.assertEqual(provider.tokenizer_path, str(self.tokenizer_dir))
        self.assertFalse(provider.trust_remote_code)
        self.assertIsNone(provider.estimate_cost_micros(10, 5))
        self.assertTrue(provider.is_local)

    def test_injected_loader_is_lazy_called_once_and_propagates_outcomes(self) -> None:
        runtime = RecordingRuntime()
        loader_calls: list[tuple[object, str, str]] = []
        provider_holder = {}

        def loader(provider, model_path, tokenizer_path):
            provider_holder["provider"] = provider
            loader_calls.append((provider, model_path, tokenizer_path))
            return runtime

        provider = LocalTransformersProvider(
            model_path=str(self.model_dir),
            tokenizer_path=str(self.tokenizer_dir),
            loader=loader,
        )
        self.assertEqual(loader_calls, [])
        first = provider.generate(MESSAGES, SCHEMA, {"temperature": 0})
        second = provider.generate(MESSAGES, SCHEMA, {"temperature": 0})
        self.assertEqual(first.text, '{"label": "pass"}')
        self.assertEqual(second.text, '{"label": "pass"}')
        self.assertEqual(first.usage.cost_micros, None)
        self.assertEqual(len(loader_calls), 1)
        self.assertEqual(loader_calls[0][0], provider)
        self.assertEqual(loader_calls[0][1], str(self.model_dir))
        self.assertEqual(loader_calls[0][2], str(self.tokenizer_dir))
        self.assertEqual(len(runtime.calls), 2)
        self.assertEqual(runtime.calls[0][0], MESSAGES)
        self.assertEqual(runtime.calls[0][1], SCHEMA)
        self.assertEqual(runtime.calls[0][2], {"temperature": 0})

        string_runtime = RecordingRuntime(result='{"label": "fail"}')
        string_provider = LocalTransformersProvider(
            model_path=str(self.model_dir), runtime=string_runtime
        )
        self.assertEqual(
            string_provider.generate(MESSAGES, SCHEMA, {}).text,
            '{"label": "fail"}',
        )

        invalid = LocalTransformersProvider(
            model_path=str(self.model_dir), runtime=RecordingRuntime(result=42)
        )
        with self.assertRaises(ProviderError) as ctx:
            invalid.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)

        missing = LocalTransformersProvider(
            model_path=str(self.model_dir), runtime=object()
        )
        with self.assertRaises(ProviderError) as ctx:
            missing.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)

        wrapped = LocalTransformersProvider(
            model_path=str(self.model_dir),
            runtime=RecordingRuntime(error=RuntimeError("fallo local")),
        )
        with self.assertRaises(ProviderError) as ctx:
            wrapped.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)

        passthrough = LocalTransformersProvider(
            model_path=str(self.model_dir),
            runtime=RecordingRuntime(
                error=ProviderError(ProviderErrorCode.INVALID_REQUEST, "ajuste inválido")
            ),
        )
        with self.assertRaises(ProviderError) as ctx:
            passthrough.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.INVALID_REQUEST)

        failing_loader = LocalTransformersProvider(
            model_path=str(self.model_dir),
            loader=lambda *_: (_ for _ in ()).throw(RuntimeError("no disponible")),
        )
        with self.assertRaises(ProviderError) as ctx:
            failing_loader.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)

        none_loader = LocalTransformersProvider(
            model_path=str(self.model_dir), loader=lambda *_: None
        )
        with self.assertRaises(ProviderError) as ctx:
            none_loader.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)

    def test_default_runtime_loads_locally_without_remote_code_or_downloads(self) -> None:
        calls = {
            "tokenizer": [],
            "model": [],
            "no_grad": 0,
            "generate": [],
            "eval": 0,
            "decode": [],
            "prompt": [],
        }

        class FakeTokenizer:
            @staticmethod
            def from_pretrained(path, **kwargs):
                calls["tokenizer"].append((path, kwargs))
                return FakeTokenizer()

            def __call__(self, prompt, return_tensors):
                calls["prompt"].append((prompt, return_tensors))
                return {"input_ids": FakeTensor([[1, 2, 3]])}

            def decode(self, generated, skip_special_tokens):
                calls["decode"].append((generated, skip_special_tokens))
                return '{"label": "pass"}'

        class FakeModel:
            @staticmethod
            def from_pretrained(path, **kwargs):
                calls["model"].append((path, kwargs))
                return FakeModel()

            def eval(self):
                calls["eval"] += 1
                return self

            def generate(self, **kwargs):
                calls["generate"].append(kwargs)
                return FakeTensor([[1, 2, 3, 9, 10, 11]])

        class FakeTorch:
            @staticmethod
            def no_grad():
                calls["no_grad"] += 1
                return nullcontext()

        fake_torch = types.ModuleType("torch")
        fake_torch.no_grad = FakeTorch.no_grad
        fake_transformers = types.ModuleType("transformers")
        fake_transformers.AutoTokenizer = FakeTokenizer
        fake_transformers.AutoModelForCausalLM = FakeModel

        provider = LocalTransformersProvider(
            model_path=str(self.model_dir),
            tokenizer_path=str(self.tokenizer_dir),
            model_id="local-judge",
        )
        with patch.dict(
            sys.modules, {"torch": fake_torch, "transformers": fake_transformers}
        ):
            response = provider.generate(
                MESSAGES, SCHEMA, {"max_new_tokens": 16}
            )
            second = provider.generate(
                MESSAGES, SCHEMA, {"max_new_tokens": 8}
            )
            with self.assertRaises(ProviderError) as ctx:
                provider.generate(MESSAGES, SCHEMA, {"max_new_tokens": 0})
            self.assertEqual(ctx.exception.code, ProviderErrorCode.INVALID_REQUEST)

        self.assertEqual(response.text, '{"label": "pass"}')
        self.assertEqual(second.text, '{"label": "pass"}')
        self.assertEqual(response.usage.calls, 1)
        self.assertEqual(response.usage.input_tokens, 3)
        self.assertEqual(response.usage.output_tokens, 3)
        self.assertEqual(response.usage.cost_micros, None)
        expected_options = {"local_files_only": True, "trust_remote_code": False}
        self.assertEqual(
            calls["tokenizer"], [(str(self.tokenizer_dir), expected_options)]
        )
        self.assertEqual(
            calls["model"], [(str(self.model_dir), expected_options)]
        )
        self.assertEqual(calls["eval"], 1)
        self.assertEqual(len(calls["generate"]), 2)
        self.assertEqual(calls["generate"][0]["max_new_tokens"], 16)
        self.assertFalse(calls["generate"][0]["do_sample"])
        self.assertEqual(calls["generate"][1]["max_new_tokens"], 8)
        self.assertEqual(calls["no_grad"], 2)
        self.assertEqual(calls["decode"][0][1], True)
        self.assertIn("RESPONSE_SCHEMA:", calls["prompt"][0][0])
        self.assertIn("DATO: evalúa esta respuesta.", calls["prompt"][0][0])
        self.assertEqual(len(calls["tokenizer"]), 1)
        self.assertEqual(len(calls["model"]), 1)
        # Las rutas locales son explícitas en el loader, no se descargan pesos.
        self.assertEqual(calls["tokenizer"][0][1]["local_files_only"], True)

    def test_default_runtime_reports_import_failure_as_unavailable(self) -> None:
        provider = LocalTransformersProvider(model_path=str(self.model_dir))
        empty_transformers = types.ModuleType("transformers")
        with patch.dict(sys.modules, {"transformers": empty_transformers}):
            with self.assertRaises(ProviderError) as ctx:
                provider.generate(MESSAGES, SCHEMA, {})
        self.assertEqual(ctx.exception.code, ProviderErrorCode.PROVIDER_UNAVAILABLE)


class LocalProviderIntegrationTests(JudgeFixture):
    def test_local_provider_runs_judgment_with_unknown_known_cost_contract(self) -> None:
        self.prepare()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            model_dir = root / "local-judge-model"
            tokenizer_dir = root / "local-judge-tokenizer"
            model_dir.mkdir()
            tokenizer_dir.mkdir()
            runtime = RecordingRuntime(
                result=ProviderResponse(
                    text=canonical_json_text(judgment_payload()),
                    usage=ProviderUsage(
                        calls=1,
                        input_tokens=33,
                        output_tokens=14,
                        cost_micros=None,
                    ),
                )
            )
            loaded: list[tuple[str, str]] = []

            def loader(provider, model_path, tokenizer_path):
                loaded.append((model_path, tokenizer_path))
                return runtime

            provider = LocalTransformersProvider(
                model_path=str(model_dir),
                tokenizer_path=str(tokenizer_dir),
                model_id="local-judge",
                model_revision="rev-1",
                loader=loader,
            )
            self.assertEqual(loaded, [])
            input_ = self.make_input(response_id="resp-local")
            judgment = run_principle_judgment(
                self.store,
                input_,
                provider=provider,
                run_id="local-judge-run",
                actor_id="author",
                judge_id="local-judge",
                expected_revision=self.rev(),
            )
            self.assertEqual(judgment.label, "pass")
            self.assertEqual(judgment.provider_id, "local-transformers")
            self.assertEqual(judgment.model_id, "local-judge")
            self.assertEqual(judgment.model_revision, "rev-1")
            self.assertEqual(get_judgment(self.store, PROJECT_ID, judgment.judgment_id), judgment)
            run = get_judgment_run(self.store, PROJECT_ID, "local-judge-run")
            self.assertEqual(run.status, "completed")
            self.assertFalse(run.cost_known)
            self.assertIsNone(run.cost_micros)
            self.assertEqual(run.input_tokens, 33)
            self.assertEqual(run.output_tokens, 14)
            self.assertEqual(run.calls, 1)
            self.assertEqual(loaded, [(str(model_dir), str(tokenizer_dir))])
            self.assertEqual(len(runtime.calls), 1)
            self.assertEqual(runtime.calls[0][1]["type"], "object")
            self.assertIsInstance(runtime.calls[0][2], dict)
            self.assertEqual(
                self.store.list_judgments(PROJECT_ID),
                (judgment,),
            )


if __name__ == "__main__":
    unittest.main()
