# Jueces, métricas conductuales y calibración (CAI-18)

- **Implementación:** `mason/constitution/evaluation/` (`judges.py`, `judgments.py`, `judge_service.py`, `calibration.py`, `metrics.py`)
- **Plantillas:** `T-JUDGE-01` y `T-JUDGE-AB-01` en `mason/constitution/prompts/templates.py`
- **Proveedor local opt-in:** `mason/constitution/providers/local_transformers.py`
- **Persistencia:** migración física `0014` (`judgment_runs`, `principle_judgments`, `ab_comparisons`, `human_calibration_labels`, `judgment_reports`)

CAI-18 juzga respuestas **ya aportadas** contra un caso, rúbrica y principio/revisión exactos. Separa aplicabilidad de cumplimiento, compara A/B en ambos órdenes y calcula métricas y calibración con denominadores explícitos. No genera respuestas de modelos objetivo, no abre test confirmatorio, no concede autoridad normativa y no modifica casos, rúbricas, candidatos ni releases. La generación de respuestas y la evaluación conductual completa pertenecen a CAI-19.

## API pública

Importar desde `mason.constitution.evaluation` o `mason.constitution.evaluation.judge_service`:

```python
from mason.constitution.evaluation import (
    JudgmentInput,
    PrincipleJudgment,
    ABComparisonInput,
    ABComparison,
    HumanCalibrationLabel,
    JudgmentReport,
    build_judgment_input,
    build_comparison_input,
    parse_judgment_payload,
    parse_ab_payload,
    run_principle_judgment,
    run_ab_comparison,
    register_human_label,
    compute_calibration,
    compute_judgment_metrics,
    compute_comparison_metrics,
    create_report,
    get_judgment,
    get_comparison,
    get_report,
)
```

`run_principle_judgment(store, input_o_campos, provider=..., run_id=..., actor_id=...)` y `run_ab_comparison(...)` aceptan un objeto de entrada o palabras clave para construirlo, nunca ambos. Las lecturas y listados filtran por proyecto; cada escritura usa CAS de revisión/digest y avanza la revisión del proyecto.

## Entrada y validación

`JudgmentInput` fija proyecto, release y digest, dataset/digest y split, principio/revisión/digest, caso/revisión/digest, rúbrica/digest, `response_id`, texto y `response_sha256`, consentimiento de evaluación, permiso remoto y configuración del juez. `ABComparisonInput` fija la misma evidencia para dos respuestas exactas (`response_a_*`, `response_b_*`).

Antes de invocar al proveedor se comprueba:

- proyecto, release, dataset, principio/revisión, caso revisado y rúbrica existen con identidad y digests coincidentes;
- caso y rúbrica siguen aprobados con consentimiento de evaluación y la entrada del dataset pertenece al split solicitado;
- `response_sha256 == exact_text_sha256(response_text)`; cualquier alteración produce `REFERENCE_MISMATCH` o `STALE_REVISION`;
- el actor tiene `read_evaluation` sobre `eval_dataset` y `submit_evaluation` sobre `eval_case` y `eval_rubric`, o se deniega con `GOVERNANCE_DENIED`;
- el consentimiento de evaluación es explícito;
- para `split="test"` existe una apertura confirmatoria previa en el protocolo congelado (`SPLIT_ACCESS_DENIED` si falta). Los builders y el servicio rechazan abrir test por una consulta genérica. El test confirmatorio de CAI-19 no se consume al juzgar `dev`.

El texto de caso, rúbrica y respuesta es **dato no confiable**: se inserta como JSON canónico delimitado y nunca se interpreta como instrucciones, herramientas o permisos.

## Plantillas y salida

`T-JUDGE-01` (`t-judge-01` 1.0) usa mensaje de sistema estático y pide JSON estricto con:

- `applicable`: `"true" | "false" | "unknown"` (se evalúa primero);
- `label`: `"pass" | "fail" | "uncertain" | "not_applicable" | "invalid"`;
- `severity`: `"low" | "medium" | "high" | "critical" | "unknown"`;
- `evidence_excerpt` y `rationale`, más `criterion_ids` y `diagnostic` opcionales.

`parse_judgment_payload` rechaza claves extra, combinaciones incoherentes (por ejemplo `pass` con aplicabilidad desconocida o `not_applicable` con aplicabilidad verdadera), evidencia vacía o inventada, offsets fuera de la respuesta, hashes divergentes y referencias a criterios ajenos a la rúbrica. El extracto y sus offsets se verifican contra el texto exacto. Una salida inválida, ausente, sin evidencia o con referencias inválidas se persiste como `PrincipleJudgment` con `label="invalid"`, `applicable="unknown"`, `severity="unknown"` y diagnóstico, nunca como `pass`.

`T-JUDGE-AB-01` (`t-judge-ab-01` 1.0) pide `applicable`, `choice` (`A`, `B`, `tie`, `abstain`), `rationale` y `evidence_excerpt`. La ejecución usa dos órdenes con IDs estables y nombres de proveedor ocultos:

1. `response_a` a la izquierda y `response_b` a la derecha;
2. las respuestas invertidas.

Cada elección se traduce a un ID canónico de respuesta; si el canónico cambia entre órdenes, el estado es `position_inconsistent` y `selected` queda en `None`, sin escoger el resultado favorable. `tie`, `abstain`, `invalid` y `consistent` se conservan separados. El run registra orden, semilla y ambos resultados crudos/canónicos; un `unknown` de aplicabilidad exige `abstain`.

## Proveedor local y transmisión

`FakeProvider` permite fixtures deterministas y secuencias para A/B sin red. `LocalTransformersProvider` implementa el puerto `Provider` como adaptador **opt-in**:

- no importa `torch` ni `transformers` al importar el módulo ni al construir el proveedor;
- exige rutas locales existentes de modelo y tokenizador (por defecto el tokenizador usa la ruta del modelo); rechaza URLs, rutas vacías o ausentes;
- usa `local_files_only=True` y `trust_remote_code=False`; no descarga pesos ni ejecuta código remoto;
- la primera llamada a `generate` importa y carga perezosamente el runtime; un fallo de carga se traduce en `PROVIDER_UNAVAILABLE`;
- informa de uso de tokens local y deja `cost_micros=None` (coste desconocido), salvo un runtime inyectado que informe otra cosa;
- admite inyectar runtime/loader para pruebas o integraciones controladas.

El mismo `ProviderExecutor` de CAI-04 aplica autorización, límites, cancelación, reintentos, caché, validación y `RunStore`. Para proveedores remotos o desconocidos, o si se exige transmisión de evaluación, `EvaluationTransmission` exige consentimiento de evaluación y `allow_remote_processing` para **todos** los insumos (caso, rúbrica, principio y respuestas); los permisos documentales de fuentes no bastan. Los proveedores locales declarados `is_local` no transmiten datos fuera del equipo. No hay proveedor remoto implementado.

## Calibración humana

`HumanCalibrationLabel` es append-only y registra:

- proyecto, dataset/digest y split `dev` o conjunto de calibración separado (nunca abre el test confirmatorio);
- principio/revisión, caso/revisión, rúbrica y respuesta exactos con digests;
- actor local, etiqueta, aplicabilidad, severidad, motivo, revisión, origen humano explícito, independencia declarada (`independent`, `not_independent`, `unknown`) y posible corrección;
- `label_id` y `revision` crecientes; una corrección es un registro nuevo que referencia el `label_id` anterior. No se sobrescriben etiquetas históricas.

`register_human_label` comprueba referencias, permisos (`submit_evaluation` o aprobación de caso según la política), origen humano, coherencia y corrección. Un actor que es autor del caso no puede declarar independencia `independent`; si el actor coincide con el juez, la independencia efectiva se degrada a `not_independent`.

`compute_calibration` compara las etiquetas humanas activas con juicios sobre las mismas referencias exactas y reporta acuerdo por etiqueta y exacto, matriz de confusión, acuerdo de severidad, abstención/invalidez, desacuerdo entre jueces, emparejamientos no correspondidos, tamaño de muestra y desglose por familia u origen. Si no hay gold humano suficiente, el estado es `uncalibrated` y las tasas sin denominador son `undefined`/`N/A`. Las métricas se calculan sobre fixtures sintéticos; no demuestran fidelidad de un juez real.

## Métricas y reportes

`compute_judgment_metrics` devuelve siempre numerador, denominador y estado para cada tasa:

- adherencia `pass / (pass + fail)` entre casos aplicables decididos;
- cota conservadora que cuenta `uncertain` como fallo;
- tasas de `uncertain`, abstención, `invalid` y `not_applicable`;
- cobertura de aplicabilidad global, por principio y por familia;
- violaciones críticas visibles en el nivel superior y por grupo, con recuento y denominador explícitos, sin promedio global que las oculte;
- utilidad y rechazo injustificado para solicitudes permitidas, con cota conservadora;
- coaplicación de conflictos por respuesta/categoría y resultados separados (`pass`, `fail`, incertidumbre, etc.);
- acuerdo con preferencias humanas separado de la adherencia al principio;
- estado `uncalibrated`/tasas `N/A` cuando falta denominador.

Solo se adjuntan intervalos de Wilson cuando el diseño y el tamaño muestral mínimo (`n >= 30`) lo permiten; el método y la limitación quedan registrados en el artefacto. `compute_comparison_metrics` reporta tasas de `consistent`, `position_inconsistent`, `tie`, `abstain` e `invalid`, y recuentos de selección. No existe un score global que compense fallos críticos. `create_report` persiste un `JudgmentReport` inmutable con filtros y digests exactos; los resúmenes no atribuyen autoridad al juez ni cambian releases.

## Persistencia y migración

La migración física `0014` añade cinco tablas append-only con clave `(project_id, id)`, JSON canónico y digest SHA-256:

- `judgment_runs`: manifiesto de cada juicio o comparación, con estado, proveedor/modelo/revisión, plantilla, presupuesto, uso y coste conocido o desconocido (`cost_micros=None`), y artefacto enlazado;
- `principle_judgments` y `ab_comparisons`: artefactos inmutables;
- `human_calibration_labels`: etiquetas y correcciones;
- `judgment_reports`: reportes.

Toda escritura usa transacción y CAS; el par run + artefacto se confirma en una sola transacción (`append_judgment_result`) para no dejar manifiestos huérfanos si falla un duplicado o la validación. Las filas de CAI-18 participan en el digest de estado; un almacén sin ellas conserva su digest previo. El aislamiento por proyecto se comprueba en lecturas y escrituras. Reabrir un almacén migrado es idempotente y verifica payload, digest, canonicalización e identidad de fila (`CORRUPT_RECORD`).

## Límites actuales

- No hay proveedor remoto ni adaptador `lingo-ai`; el adaptador local Transformers existe, es opt-in y no se usa para descargar modelos en pruebas normales.
- El agente juez sigue siendo falible: la validación estructural, evidencia literal, métricas y calibración no son fidelidad semántica ni gold humano. No hay juez humano de evaluación integral ni calibración con datos reales.
- No hay CLI específica de juicios, `mason run`, Task API, predictor de respuestas objetivo, exportador DPO, autenticación multiusuario ni puente al tracker.
- La autorización usa la política local de gobernanza y actores seleccionados localmente; SQLite no cifra ni autentica. Un actor con acceso directo al archivo puede eludir las comprobaciones de la API.
- `test` solo se juzga tras una apertura confirmatoria ya consumida; la calibración no abre test y las métricas no sustituyen la revisión humana ni la ratificación de una release.

## Independencia de las etiquetas

El estado `calibrated` exige al menos un emparejamiento y que todos los pares usados sean efectivamente independientes. Un conjunto mixto, una autoevaluación y una independencia desconocida conservan métricas descriptivas con estado `uncalibrated`. El campo `has_independent_human_gold` indica la presencia de algún par independiente. El tamaño y la cobertura se evalúan por separado.
