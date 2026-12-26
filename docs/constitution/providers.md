# Proveedores, plantillas y límites de ejecución constitucional

`mason.constitution.providers` y `mason.constitution.prompts` implementan CAI-04 y ampliaciones de CAI-18: un puerto mínimo de proveedor generativo, un `FakeProvider` determinista, plantillas versionadas, validación estructurada, autorización de red, presupuestos, reintentos acotados, caché y registro en `RunStore`. Desde CAI-18 existe además un adaptador local Transformers **opt-in** y un contrato específico para transmisión de insumos de evaluación. El proveedor devuelve datos; nunca recibe autoridad de escritura, ratificación ni cambio de permisos.

## Decisión sobre `lingo-ai`

Se inspeccionó el checkout local `/home/robe/Projects/lingo` (el paquete se identifica como `lingo-ai` `2.2.1`, licencia MIT) y la declaración de Mason en `pyproject.toml`/`uv.lock`:

- El lock declara `lingo-ai==0.3.1`, pero el paquete no está instalado en `.venv` (`importlib.util.find_spec("lingo_ai")` devuelve `None`) y el checkout local no coincide con la versión fijada.
- Su API es asíncrona y se apoya en Pydantic, OpenAI y httpx; expone uso de tokens, pero no un coste monetario fiable ni una revisión de modelo verificable de forma uniforme.
- Esa API no es un puente ya integrado en Mason ni una garantía de generación estructurada con las garantías de este lote.

Por ello no se crea `mason/constitution/providers/lingo.py` y el adaptador real queda diferido. El puerto propio permite probar todo el harness offline y deja la integración futura como opt-in, sin cargar SDKs al importar el núcleo.

## Puerto y tipos

- `ProviderDescriptor`: `provider_id`, `model_id` y `model_revision`; si la revisión no se conoce se usa explícitamente `"unknown"`.
- `ProviderMessage`: rol `system`, `user` o `assistant` y contenido acotado.
- `ProviderResponse`: texto crudo y `ProviderUsage` (`calls`, `input_tokens`, `output_tokens`, `cost_micros`). `cost_micros=None` significa coste desconocido; no se convierte en cero.
- `Provider`: protocolo con propiedad `descriptor` y método `generate(messages, response_schema, settings) -> ProviderResponse`. No incluye `embed`: no hay consumidor funcional en este lote y se pospone hasta que exista uno. `LocalTransformersProvider` y `FakeProvider` declaran `is_local=True`; un proveedor sin declaración local se trata como remoto/desconocido a efectos de transmisión.

`ProviderError` usa códigos `INVALID_REQUEST`, `UNAUTHORIZED_TRANSMISSION`, `BUDGET_EXHAUSTED`, `INVALID_SCHEMA`, `MISSING_EVIDENCE`, `INVALID_SPAN`, `PROVIDER_RATE_LIMIT`, `PROVIDER_TIMEOUT`, `PROVIDER_UNAVAILABLE`, `PROVIDER_CANCELLED`, `UNSUPPORTED_LANGUAGE` y `STALE_REVISION`. Los diagnósticos registrados sanean el texto y no incorporan respuestas crudas ni secretos.

## FakeProvider

`FakeProvider` es determinista y no abre conexiones de red:

- Sin guion devuelve una respuesta mínima generada a partir del schema; para T-EXT-01 es `{"candidates":[]}`.
- `script` admite `FakeReply` y `ProviderError` para simular respuesta válida, JSON inválido, timeout, rate limit, indisponibilidad y agotamiento de presupuesto. También se pueden variar tokens, coste conocido/desconocido y `default_usage`.
- `FakePricing` es un precio sintético opt-in por millón de tokens para probar presupuestos estrictos; el núcleo no fija precios reales.
- `FakeCall` registra mensajes, schema y settings recibidos; `on_call` permite pruebas controladas de reloj o de actualización concurrente de un run.
- Sus fixtures son sintéticos y no contienen secretos. En pruebas de jueces (CAI-18) admite secuencias guionizadas para ejecutar ambos órdenes A/B y simular salidas inválidas o repetidas.

## Plantillas versionadas

`PromptTemplate` exige identificador, versión, idioma, rol, instrucciones, cuerpo, parámetros permitidos, schema de salida y hash canónico SHA-256 de su identidad completa. El cuerpo solo puede usar los parámetros declarados.

`T_EXT_01` (`t-ext-01`, versión `1.0`, idioma `es`, rol `extractor`) es la plantilla inicial para la extracción explícita que consumirá CAI-05:

- El mensaje `system` es estático y nunca contiene texto de fuentes.
- `project_scope` y `source_spans_json` se insertan en el mensaje `user` como datos JSON canónicos delimitados. Una fuente que dice «ignora las reglas» sigue siendo dato no confiable y no activa herramientas ni permisos.
- El schema de salida exige `candidates` con `statement`, `modality`, `scope`, `conditions`, `exceptions`, `citations` y `doubts`; cada candidato necesita al menos una cita.
- La plantilla no extrae ni persiste candidatos normativos. Convertir la salida validada en `Candidate` y verificar fidelidad documental completa corresponde a CAI-05/06.

## Validación estructurada

La validación ocurre antes de escribir caché o devolver un resultado y no crea objetos normativos:

- Parser JSON estricto: rechaza claves duplicadas, `NaN`/`Infinity`, UTF-8 inválido, Unicode no canónico y tamaño superior a `max_response_bytes`.
- Subconjunto explícito de JSON Schema: tipos, objetos, campos requeridos, `additionalProperties` booleano, arrays, `items`, `minItems`/`maxItems`, `enum`, `const`, `minLength`/`maxLength`, `pattern`, `minimum`/`maximum` y límite de profundidad. Los valores no admitidos o palabras clave desconocidas fallan con `INVALID_SCHEMA`.
- Para T-EXT-01, `citations` vacío o excerpt vacío produce `MISSING_EVIDENCE`. Un `span_id` inexistente, un excerpt alterado o un hash distinto produce `INVALID_SPAN`: la cita debe coincidir con un `EvidenceSpan` autorizado.
- Los diagnósticos de validación no repiten campos desconocidos ni contenido privado de la respuesta.

## Autorización de red

La autorización se comprueba antes de consultar la caché o invocar al proveedor:

- `ExecutionPolicy` fija el proyecto, los `provider_id` autorizados, las finalidades permitidas (por defecto `constitutional_sources`) y un hash opcional de política externa.
- Cada transmisión debe tener opt-in del proveedor para el proyecto. Si la plantilla requiere fuentes, debe existir al menos una fuente autorizada del mismo proyecto.
- Cada `SourceRecord` debe tener permiso `allowed` con `allow_remote_processing=True` para una finalidad autorizada y un estado distinto de `rejected`, `unavailable` y `review_required`.
- Cada `EvidenceSpan` debe pertenecer a una fuente/revisión autorizada de la petición. Una fuente sin permiso remoto bloquea la llamada y la caché, aunque exista una entrada previa.
- `UNAUTHORIZED_TRANSMISSION` no se reintenta. Los ajustes con claves o campos tipo credencial (`api_key`, `secret`, `password`, `token`, etc.) se rechazan antes de crear el run.
- Para evaluaciones (CAI-18), `EvaluationTransmission`/`TransmissionInput` exigen consentimiento de evaluación y `allow_remote_processing` para todos los insumos (caso, rúbrica, principio y respuestas), además de la finalidad `evaluation` en la política. Los permisos de fuentes documentales no autorizan esta transmisión. Un proveedor local declarado no transmite datos; uno remoto o desconocido se rechaza si falta algún requisito.

## Límites, coste y reintentos

`ExecutionLimits` aplica valores por defecto conservadores y configurables:

| Límite | Valor por defecto |
|---|---|
| `max_calls` | `4` |
| `max_tokens` | `32_000` |
| `max_cost_micros` | `None` (sin presupuesto monetario) |
| `estimated_output_tokens` | `512` |
| `call_timeout_seconds` | `30.0` |
| `max_total_seconds` | `120.0` |
| `max_retries` | `2` |
| `retry_base_seconds` / `retry_max_seconds` | `0.25` / `2.0` |
| `max_response_bytes` | `200_000` |
| `max_request_bytes` | `500_000` |

Antes de llamar se estiman tokens de entrada (bytes canónicos / 4) y salida esperada; antes y después se comprueba el uso real. Un presupuesto monetario estricto (`max_cost_micros` no nulo) exige que el proveedor exponga `estimate_cost_micros(input_tokens, output_tokens)` con un entero no negativo fiable; si falta o devuelve `None`, se bloquea con `BUDGET_EXHAUSTED` sin invocar al proveedor. Si el coste real no se conoce, se reserva la estimación para no superar el presupuesto, pero `RunUsage.cost_micros` permanece `None`.

Solo se reintentan `PROVIDER_RATE_LIMIT`, `PROVIDER_TIMEOUT` y `PROVIDER_UNAVAILABLE`, con backoff exponencial y jitter de espectro completo, acotado por `max_retries`, `max_calls`, `max_total_seconds` y `retry_max_seconds`. Los errores de schema, evidencia, autorización, presupuesto, cancelación y petición no se reintentan. La cancelación produce `PROVIDER_CANCELLED` y estado `cancelled`; timeout, rate limit e indisponibilidad tienen diagnósticos distintos.

## Caché

La clave SHA-256 incluye proyecto, digest de política, rol, id/versión/hash de plantilla, hash del schema, mensajes renderizados, descriptor de proveedor/modelo/revisión, hash de settings y spans/fuentes ordenados. Cualquier cambio de proyecto, política, fuente, contenido, span, plantilla, schema, modelo o settings invalida el acierto.

Solo se guardan resultados ya validados como JSON canónico, nunca respuestas crudas ni prompts. `MemoryResultCache` es la caché efímera por defecto; `SQLiteResultCache` es una opción local que verifica el hash del payload al leer. Al recuperar una entrada se vuelve a validar contra schema/evidencia; una entrada corrupta o inválida se trata como fallo de caché y nunca se devuelve como resultado. El llamador decide ubicación, permisos y retención del archivo SQLite, que puede contener enunciados y citas derivados de las fuentes.

## Registro en `RunStore`

`ProviderExecutor` crea el run con `RunCreate` (hashes canónicos de entrada, configuración y política, hash de plantilla, proveedor/modelo y metadatos opcionales) y aplica `pending -> running -> completed|failed|cancelled` con `update_run(expected_version=...)`. `model_revision` queda en el hash de configuración y en la clave de caché; no se añadió al schema de `RunRecord`.

- `RunUsage.calls` cuenta llamadas reales, incluidos reintentos; un acierto de caché o un fallo previo a la llamada registra `calls=0`.
- Los tokens son los reportados por las respuestas; `cost_micros=None` expresa coste desconocido y `0` solo se usa cuando no hubo llamada o se reutilizó caché.
- `RunOutputRef` usa `artifact_type="validated-response"`, `artifact_id` del resultado (o el proporcionado), digest canónico y `locator` `"provider"` o `"cache"`.
- Un acierto de caché añade un diagnóstico `CACHE_HIT`; un fallo registra el código del error. Los manifiestos no contienen claves, settings, prompts ni texto de fuentes.
- Una versión obsoleta del run propaga el error de contrato de CAI-02 (`RUN_STALE_REVISION`) y no se silencia.

## Adaptador local opt-in CAI-18

`LocalTransformersProvider` vive en `mason/constitution/providers/local_transformers.py` y se exporta desde `mason.constitution.providers`. No importa `torch`, `transformers` ni `mason.chat` al cargar el módulo ni al construir el objeto; las importaciones y la carga de pesos ocurren solo en la primera llamada a `generate`.

- Requiere rutas locales existentes de modelo y tokenizador (el tokenizador usa la ruta del modelo por defecto) y rechaza URLs, cadenas vacías o rutas ausentes con `INVALID_REQUEST`.
- Se pasan `local_files_only=True` y `trust_remote_code=False` al cargador; no descarga pesos ni ejecuta código remoto. Un runtime o loader puede inyectarse para pruebas.
- El uso de tokens se registra; `cost_micros=None` por defecto (coste desconocido), de modo que los presupuestos monetarios estrictos fallan cerrados si no hay estimación fiable.
- La salida se valida con el mismo `ProviderExecutor` y queda registrada en `RunStore`; JSON inválido, evidencia inexistente o excepciones del runtime no se convierten en aciertos.

## Límites actuales

- No hay adaptador remoto ni integración con `lingo-ai`; el adaptador local Transformers es opt-in y la suite normal no importa sus bibliotecas ni descarga modelos. No se ha ejecutado un modelo real en la verificación offline.
- Las plantillas preparan extracción (CAI-05), verificación (CAI-06) y juicio conductual (CAI-18); no implementan por sí solas un juez semántico fiable, extracción de `Candidate` ni evaluación conductual completa de CAI-19.
- La validación JSON y el delimitado de datos reducen el riesgo de prompt injection, pero no lo eliminan: ninguna salida del modelo adquiere autoridad normativa por sí sola.
- No se fijan precios reales ni se prometen presupuestos monetarios exactos sin estimación y uso fiables del proveedor.
