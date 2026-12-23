# Verificación, inferencia, valores y vacíos (CAI-06)

- **Estado:** implementado con límites; ver `docs/constitution/implementation-status.md`.
- **Módulos:** `mason/constitution/extraction/` (`models.py`, `verification.py`, `implicit.py`, `values.py`, `gaps.py`), plantillas en `mason/constitution/prompts/templates.py` y persistencia en `mason/constitution/persistence/`.
- **Dependencias:** `verify_span` de CAI-03, `ProviderExecutor`/`FakeProvider` de CAI-04, `Candidate` 1.1 y spans verificados de CAI-05, y SQLite/CAS/`RunStore` de CAI-02.
- **Pruebas:** `tests/constitution/test_verification.py` y `tests/constitution/test_implicit_values.py`.

La extracción explícita no demuestra que una cita respalde la formulación propuesta. CAI-06 separa esa pregunta de los estados del candidato: guarda evaluaciones de evidencia inmutables, permite rutas opt-in de inferencia documental y valores, y registra ausencias como `GapSuggestion` separadas del IR normativo. Ninguna evaluación, ruta o sugerencia automática aprueba ni ratifica una norma.

## API pública

Las exportaciones de `mason.constitution.extraction` son diferidas para evitar ciclos con persistencia y no cargan proveedores, prompts ni modelos al importar los contratos.

```python
from mason.constitution.extraction import (
    EvidenceAssessment, AssessmentVerdict, AssessmentMethod,
    CheckResults, CheckOutcome, SpanReference,
    VerificationError, verify_candidate, deterministic_checks,
    ProposalResult, ProposalOutcome, extract_implicit, extract_values,
    GapSuggestion, GapSource, GapCoverage, GapTopicRequest, GapResult,
    GapError, suggest_gaps,
)
```

## Evaluaciones de evidencia

`EvidenceAssessment` (`schema_version="1.0"`, `record_type="evidence_assessment"`) es inmutable y append-only. Campos principales:

- `assessment_id`, `project_id`, `run_id`, `candidate_id` y `candidate_digest_sha256`: la evaluación queda ligada a la versión exacta del candidato.
- `spans`: referencias `SpanReference` con `span_id`, digest del span, identidad de fuente/revisión documental y digest de la revisión. Deben coincidir con la evidencia del candidato.
- `verdict`: `supported`, `partially_supported`, `contradictory`, `insufficient` o `requires_context`.
- `method`: `deterministic`, `semantic` o `combined`.
- `checks`: resultados separados de `modality`, `scope`, `conditions` y `exceptions`, cada uno `supported`, `partially_supported`, `contradictory`, `omitted`, `insufficient` o `not_applicable`.
- `reason`, `uncertainty`, `created_at`; procedencia opcional de plantilla (`template_id`, `template_version`, `template_sha256`), proveedor/modelo y `provider_run_id`.
- `shares_extractor_provider_model`: `None` si no se puede determinar el run extractor, o booleano según coincidan proveedor y modelo. Una evaluación combinada exige plantilla, proveedor y run de proveedor; una determinista no puede llevar procedencia semántica.

`EvidenceAssessment.to_dict()`/`from_dict()` son estrictos y canonicalizables. `digest_sha256` es el SHA-256 del JSON canónico; una evaluación nueva no modifica el candidato ni su estado. Una edición del candidato deja las evaluaciones anteriores como históricas y exige otra evaluación.

### `verify_candidate`

```python
assessment = verify_candidate(
    store=store, reader=reader, candidate_id=candidate_id,
    policy=policy, project_scope="solicitudes", run_id="verify-1",
    provider=provider,          # opcional; None => solo determinista
    expected_candidate_digest=candidate_digest,
    limits=limits, should_cancel=should_cancel,
)
```

El harness, no el proveedor, obtiene el texto mediante `DocumentReader` y `verify_span`; la petición semántica se construye sobre spans y texto ya resueltos. Las comprobaciones deterministas son requisito previo:

1. Resuelve candidato, spans, revisión documental y fuente en el proyecto. Un candidato ausente, sin evidencia, con digest obsoleto o con spans de otro proyecto falla con `VerificationError` (`CANDIDATE_NOT_FOUND`, `CANDIDATE_WITHOUT_EVIDENCE`, `CANDIDATE_STALE`, `SPAN_UNAVAILABLE`, `PROJECT_MISMATCH`).
2. Ejecuta `verify_span`, que comprueba permiso vigente, historial de permisos, revisión, offsets, hash y lector curado. Un permiso revocado o span adulterado da `insufficient`; un documento parcial da `requires_context`. En ambos casos no se llama al proveedor.
3. Compara señales léxicas conservadoras en español de modalidad, ámbito, condiciones y excepciones. No declara equivalencia semántica: una cita exacta con modalidad invertida, excepción omitida o ámbito no respaldado puede quedar `contradictory` o `partially_supported`. Un texto descriptivo sin señal de modalidad queda `insufficient`.
4. Si se configura proveedor, usa `T-VERIFY-01` (`T_VERIFY_01`) mediante `ProviderExecutor`, con autorización/presupuestos/reintentos/cancelación/caché de CAI-04 y un run hijo distinto del de extracción. La caché queda ligada al candidato exacto, spans, plantilla, política, proveedor/modelo y settings.
5. Combina de forma conservadora: una contradicción, omisión o insuficiencia determinista no puede ser elevada a `supported` por el modelo; `requires_context` del modelo se conserva. El resultado semántico es un juicio provisional y debe indicar incertidumbre, además de si comparte proveedor/modelo con el extractor cuando exista el run de origen.

El run raíz (`kind="evidence-verification"`) queda `completed` con la referencia de salida canónica, o `failed`/`cancelled` con diagnóstico cuando falla el proveedor, la validación de la respuesta, el presupuesto o el commit. Una cita semántica debe usar un `span_id` entregado y un excerpt literal exacto; una cita inválida no crea evaluación. Un conflicto CAS deja el run `failed` con `ASSESSMENT_COMMIT_FAILED` y no escribe la evaluación.

## Rutas opt-in de inferencia y valores

```python
implicit = extract_implicit(..., run_id="implicit-1", enabled=True)
values = extract_values(..., run_id="values-1", enabled=True)
```

Ambas rutas están desactivadas por defecto (`enabled=False`): devuelven un resultado vacío sin invocar al proveedor, crear runs ni escribir entidades. Cuando están activas reutilizan lector, inventario, spans verificados y reglas de bloque de CAI-05:

- `extract_implicit` usa `T-IMPLICIT-01` y crea candidatos `schema_version="1.1"` con `OriginKind.DOCUMENT_IMPLICIT`, `suggested_type=ContentType.BEHAVIORAL_PRINCIPLE` y `suggested_modality=None`. La cita textual es obligatoria y se verifica antes y después de la llamada.
- `extract_values` usa `T-VALUE-01` y crea candidatos con `OriginKind.VALUE_INDUCTION`, `suggested_type=ContentType.VALUE` y `suggested_modality=None`. Un valor nunca se convierte en obligación por defecto; la persistencia rechaza modalidad o tipo distinto para `VALUE_INDUCTION`.
- Ambas reciben `project_scope` en la petición y conservan ámbito, condiciones, excepciones y dudas; adjuntan una evaluación determinista de la cita verificada. El candidato queda `proposed`; no se asigna autoridad ni aprobación.
- Un bloque omitido o fallido (idioma no soportado, fuente parcial/no autorizada, texto ausente, bloque demasiado largo, error de proveedor, payload o conflicto) deja el run raíz `partial` con diagnósticos. Un bloque con solo preguntas de revisión no crea candidatos ni evaluaciones, pero registra el span verificado y `REVIEW_QUESTION`, y marca el run `partial`.
- Repetir la ruta con la misma propuesta reutiliza span y candidato existentes sin duplicar filas, conserva el run de creación original del candidato y añade una evaluación nueva; un ID con contenido distinto falla por colisión (`SPAN_COLLISION`, `CANDIDATE_COLLISION`, `ASSESSMENT_COLLISION`). La caché puede reutilizar la respuesta del proveedor sin llamada nueva.
- `should_cancel` se propaga hasta `GenerationRequest`; la cancelación deja run parcial/fallido y no fabrica candidatos ni evaluaciones positivas.

## Sugerencias de vacío

```python
result = suggest_gaps(
    store=store, project_id=project_id, run_id="gaps-1",
    matrix=(GapTopicRequest(
        topic="acceso", scope="solicitudes", question="¿Hay regla documental?",
        sources=((source, document),), scope_complete=True,
    ),),
    enabled=True, matrix_version="1.0", reader=reader,
)
```

`GapSuggestion` (`schema_version="1.0"`, `record_type="gap_suggestion"`) es un registro separado con `gap_id`, `project_id`, `run_id`, `topic`, `scope`, `question`, `coverage`, `reason`, `inspected_sources` (`GapSource` con identidad/digests y cobertura por fuente), `matrix_version` y `created_at`. La matriz es explícita y versionada; no se persiste como entidad normativa.

- Desactivada por defecto: no crea run, sugerencias ni entidades.
- La cobertura es `known` solo si todas las fuentes inspeccionadas están completas y `scope_complete=True`; `partial` si el ámbito está incompleto con fuentes conocidas; `unknown` si no hay fuentes o alguna es parcial/sin texto/no autorizada. El contrato rechaza `known` con fuentes desconocidas o sin fuentes y `partial` con fuentes desconocidas.
- Una ausencia nunca crea `Candidate`, `PrincipleIdentity` ni `PrincipleRevision`; no infiere permiso, prohibición u obligación por silencio documental.
- Valida matriz, duplicados, proyecto, registro, digest y lector (`INVALID_MATRIX`, `PROJECT_MISMATCH`, `SOURCE_NOT_REGISTERED`, `SOURCE_CHANGED`). Un fallo de commit deja el run `failed` con diagnóstico y sin sugerencias a medias.

## Persistencia y consultas

La migración física `0002` (`m0002_assessments_gaps`) añade las tablas `evidence_assessments` y `gap_suggestions` con índices por proyecto/secuencia. Los registros son append-only: no existe reemplazo ni borrado.

En `SQLiteStore`/`PersistenceStore`:

- `EntityBatch.evidence_assessments` y `EntityBatch.gap_suggestions` añaden entidades en el mismo commit atómico y CAS que candidatos/spans.
- `get_evidence_assessment`, `list_evidence_assessments(candidate_id=, source_id=, run_id=)`; `run_id` filtra tanto el run de verificación como el run de proveedor.
- `append_evidence_assessment`; `get_gap_suggestion`, `list_gap_suggestions(run_id=, topic=, coverage=, source_id=)` y `append_gap_suggestion`.
- La validación de referencias comprueba que cada candidato tenga spans existentes en el proyecto, que las evaluaciones coincidan con el digest del candidato y de sus spans/revisiones, que los runs existan en el proyecto y que las fuentes inspeccionadas de gaps coincidan con fuente/revisión registradas y sus digests. Cualquier referencia ausente, cruzada o obsoleta falla con `REFERENCE_MISMATCH`; una entidad inválida (por ejemplo valor con modalidad) falla con `INVALID_ENTITY`.
- `ConstitutionSnapshot` sigue centrado en entidades normativas; evaluaciones y gaps se exportan/verifican canónicamente por sus contratos y se conservan al reabrir SQLite. La versión física actual es `2`; un almacén v1 migra idempotentemente sin reescribir datos.

## Plantillas versionadas

`mason.constitution.prompts` mantiene `T_EXT_01` sin cambios y añade:

- `T_VERIFY_01` (`t-verify-01` v1.0): verificación de fidelidad con schema estricto de veredicto, checks, motivo, incertidumbre y citas.
- `T_IMPLICIT_01` (`t-implicit-01` v1.0): propuestas implícitas con citas, dudas y preguntas de revisión.
- `T_VALUE_01` (`t-value-01` v1.0): valores declarados sin modalidad normativa.

Las instrucciones tratan las fuentes como datos no confiables, no como instrucciones ni permisos, y no solicitan razonamiento privado.

## Evidencia de pruebas y gold sintético

La suite completa se ejecuta con:

```bash
PYTHONPATH=. .venv/bin/python3.13 -W error::ResourceWarning -m unittest discover -s tests -t .
```

Cubre gold sintético congelado, contraejemplos, permisos/estados de evidencia, rutas opt-in, preguntas, fallos de proveedor/presupuesto/cancelación/CAS, gaps, validación de referencias obsoletas, migración v1→v2, round-trip canónico, reapertura SQLite e importación ligera. El gold sintético de verificación tiene 10 casos (`n=10`, sin muestreo real): por origen, 8 explícitos con distribución 1 `supported`, 2 `partially_supported`, 2 `contradictory`, 1 `insufficient` y 2 `requires_context`; 1 implícito y 1 de valor, ambos `supported` en la comprobación literal determinista. El caso de ausencia de fuentes del gold de gaps produce cobertura `unknown` y cero candidatos normativos.

Estos números son fixtures de contrato con `FakeProvider` y comprobaciones léxicas; no son una tasa de fidelidad de documentos reales ni tienen intervalo de confianza interpretable. No hay revisión humana ni gold humano en esta entrega.

## Límites y decisiones abiertas

- No hay proveedor LLM real, adaptador real de `DocumentIR`, embeddings, OCR, CLI constitucional ni Task API. Las pruebas son offline con `FakeProvider` y lectores curados.
- Las señales deterministas son léxicas y conservadoras en español; pueden producir falsos positivos/negativos ante formulaciones mixtas o complejas. La combinación conservadora impide elevar contradicciones/omisiones detectadas, pero no sustituye calibración con gold humano.
- La verificación semántica usa un run distinto y registra independencia de proveedor/modelo, pero no puede garantizar independencia epistémica; un mismo modelo puede compartir sesgos.
- El verificador no reescribe ni promueve candidatos, no asigna autoridad y no implementa aprobación humana/relaciones formales (CAI-08).
- La inducción desde feedback de participantes y `StatementInput` no existen todavía en el checkout; esta entrega cubre solo documentos autorizados. La matriz de gaps es explícita y la aporta el llamador; no hay política persistida de temas ni reconciliación automática de vacíos.
- La verificación de spans depende de la integridad del lector curado y de la conservación de revisiones/permisos; el tratamiento de documentos complejos y el adaptador real de `DocumentIR` siguen pendientes.
