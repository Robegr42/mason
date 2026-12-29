# Persistencia local y RunStore (CAI-02)

- **Implementación:** `mason/constitution/persistence/`
- **Decisión de backend:** `docs/constitution/adr/0002-constitutional-persistence.md`
- **Contrato de entidades:** `docs/constitution/core-schema-v1.md`

La persistencia constitucional es local y usa solo `sqlite3` de la biblioteca estándar. Un archivo SQLite (o `:memory:`) es la fuente de verdad de proyectos, entidades del núcleo, entidades contractuales documentales, eventos y runs. El núcleo de CAI-01 no depende de este paquete.

## API pública

Importar desde `mason.constitution.persistence`:

```python
from mason.constitution.persistence import (
    EntityBatch,
    PersistenceError,
    PersistenceErrorCode,
    RunCreate,
    RunOutputRef,
    RunStatus,
    RunUsage,
    SQLiteStore,
)
```

`SQLiteStore` implementa los puertos `ConstitutionRepository`, `RunStore` y `PersistenceStore`. Se puede usar como contexto (`with SQLiteStore(path) as store:`) o cerrando explícitamente con `close()`. Un `clock` opcional permite timestamps deterministas en pruebas.

### Proyectos y estado

- `create_project(project)` crea el proyecto con revisión `1` y un evento `create`. Falla con `PROJECT_ALREADY_EXISTS` si el ID existe.
- `get_project(project_id)`, `list_projects()`.
- `get_state(project_id)` devuelve `RepositoryState(project_id, revision, digest_sha256)`. El digest cubre el proyecto, la revisión y los digests de todas las entidades del proyecto, de forma determinista.
- `load_snapshot(project_id)` carga un `ConstitutionSnapshot`, lo valida con `validate_snapshot` y falla con `INVALID_AGGREGATE` si el estado almacenado dejó de ser coherente.
- `list_events(project_id)` devuelve `ProjectEvent` en orden estable de `sequence`.

### Escritura atómica y CAS

Toda escritura usa `commit(project_id, EntityBatch(...), expected_revision=... )` o `expected_digest=...`. Es obligatorio indicar al menos uno de los dos; si la versión o el digest no coinciden se produce `STALE_REVISION` sin modificar entidades, eventos ni revisión.

`EntityBatch` acepta tuplas de entidades:

| Campos `append` | Tabla | Mutable |
|---|---|---|
| `sources` (`SourceRecord`) | `sources` | No (append-only) |
| `document_revisions` (`DocumentRevision`) | `document_revisions` | No |
| `evidence_spans` (`EvidenceSpan`) | `evidence_spans` | No |
| `principles` (`PrincipleIdentity`) | `principle_identities` | Sí (`replace_principles`) |
| `candidates` (`Candidate`) | `candidates` | Sí (`replace_candidates`) |
| `revisions` (`PrincipleRevision`) | `principle_revisions` | No |
| `relations` (`Relation`) | `relations` | Sí (`replace_relations`) |
| `conflicts` (`ConflictRecord`) | `conflicts` | Sí (`replace_conflicts`) |
| `decisions` (`ReviewDecision`) | `review_decisions` | No |
| `drafts` (`ConstitutionDraft`) | `constitution_drafts` | Sí (`replace_drafts`) |
| `evidence_assessments` (`EvidenceAssessment`) | `evidence_assessments` | No (append-only) |
| `gap_suggestions` (`GapSuggestion`) | `gap_suggestions` | No (append-only) |

- Añadir una clave existente produce `DUPLICATE_ENTITY`.
- Reemplazar una entidad sin fila previa produce `ENTITY_NOT_FOUND`.
- Reemplazar una entidad inmutable (revisiones, decisiones, fuentes, revisiones documentales, spans) se rechaza con `IMMUTABLE_ENTITY`; no hay operación de borrado.
- En cada commit se valida primero el snapshot resultante y las transiciones de candidato, conflicto y borrador. Un agregado inválido produce `INVALID_AGGREGATE`; una transición inválida, `INVALID_TRANSITION`.
- Las entidades con `project_id` deben pertenecer al proyecto destino (`PROJECT_MISMATCH`). `DocumentRevision` y `EvidenceSpan` no tienen `project_id` en el contrato v1 y se almacenan bajo el proyecto indicado en el commit y en las consultas.
- Los byte arrays canónicos se guardan con el SHA-256 exacto; no se normaliza Unicode.

Atajos de append: `append_source`, `append_document_revision`, `append_evidence_span`, `append_evidence_assessment` y `append_gap_suggestion`. Existen lectores por ID y listados por proyecto, con filtros opcionales (`list_sources(source_id=...)`, `list_document_revisions(document_id=...)`, `list_evidence_spans(document_id=...)`, `list_principle_revisions(principle_id=...)`, `list_evidence_assessments(candidate_id=, source_id=, run_id=)` y `list_gap_suggestions(run_id=, topic=, coverage=, source_id=)`).

### Evaluaciones y vacíos (CAI-06)

- `get_evidence_assessment(project_id, assessment_id)` y `list_evidence_assessments(project_id, *, candidate_id=None, source_id=None, run_id=None)`. El filtro `run_id` coincide con el run de verificación o con el run de proveedor de la evaluación.
- `get_gap_suggestion(project_id, gap_id)` y `list_gap_suggestions(project_id, *, run_id=None, topic=None, coverage=None, source_id=None)`. `coverage` acepta `GapCoverage` o su valor textual; `source_id` filtra por fuentes inspeccionadas.
- Las evaluaciones exigen un candidato existente en el proyecto con el mismo digest canónico, spans existentes en el proyecto con identidad y digests coincidentes, revisión documental existente con digest coincidente, y runs de verificación/proveedor existentes en el proyecto. Los spans referenciados deben coincidir con la evidencia del candidato.
- Las sugerencias de vacío exigen un run existente en el proyecto y que cada fuente/revisión inspeccionada exista con sus digests canónicos y correspondencia mutua.
- Cualquier referencia ausente, de otro proyecto, obsoleta o con digest distinto produce `REFERENCE_MISMATCH`. Un candidato `VALUE_INDUCTION` sin `ContentType.VALUE` o con modalidad normativa produce `INVALID_ENTITY`; una evaluación determinista con proveedor también.
- Ambas entidades son exportables por `to_dict()`/`from_dict()` con JSON canónico y `digest_sha256`; `load_snapshot` sigue centrado en entidades normativas y no las incluye.

### RunStore

`create_run(RunCreate(...))` crea un manifiesto en estado `pending` con `version=1`. `get_run`, `list_runs(kind=..., status=...)`, `update_run(expected_version=..., ...)` y `resume_run(...)` operan siempre con `project_id`.

- Estados: `pending`, `running`, `paused`, `completed`, `partial`, `failed`, `cancelled`, con transiciones explícitas en `RUN_STATUS_TRANSITIONS`.
- `update_run` exige `expected_version`; una versión obsoleta produce `RUN_STALE_REVISION`. Una transición no permitida produce `INVALID_RUN_STATE`.
- `resume_run` solo reanuda runs `paused` hacia `running`; exige que `input_sha256`, `config_sha256` y `policy_sha256` coincidan con el manifiesto. Si cambiaron, falla con `RUN_INPUT_MISMATCH` y hay que crear otro run.
- `update_run` rechaza `paused -> running` con `INVALID_RUN_STATE`, incluso si esa transición figura en el mapa general de estados. Para reanudar se debe usar `resume_run`, que verifica los tres digests antes de confirmar.
- `RunRecord` guarda timestamps UTC, salidas (`RunOutputRef`), diagnósticos (`Diagnostic`) y uso (`RunUsage`, con `cost_micros=None` cuando se desconoce). El manifiesto se serializa con JSON canónico y digest SHA-256.
- El manifiesto no tiene campos para claves, tokens u otros secretos; `from_dict`/`load_run_from_json` rechazan campos desconocidos con `INVALID_RUN_RECORD`. Quien invoque el store debe mantener los secretos fuera del manifiesto.

Ejemplo mínimo:

```python
from mason.constitution.persistence import (
    EntityBatch,
    RunCreate,
    RunStatus,
    SQLiteStore,
)

with SQLiteStore("constitution.sqlite3") as store:
    state = store.create_project(project)
    state = store.commit(
        project.project_id,
        EntityBatch(principles=(identity,)),
        expected_revision=state.revision,
    )
    run = store.create_run(
        RunCreate(
            run_id="run-001",
            project_id=project.project_id,
            kind="draft_generation",
            input_sha256=...,
            config_sha256=...,
            policy_sha256=...,
        )
    )
    running = store.update_run(
        project.project_id,
        run.run_id,
        expected_version=run.version,
        status=RunStatus.RUNNING,
    )
```

## Errores estables

`PersistenceError` lleva `code`, `message` y `diagnostics` opcionales de CAI-01. Códigos de `PersistenceErrorCode`:

- Proyecto y entidades: `PROJECT_NOT_FOUND`, `PROJECT_ALREADY_EXISTS`, `PROJECT_MISMATCH`, `ENTITY_NOT_FOUND`, `DUPLICATE_ENTITY`, `IMMUTABLE_ENTITY`.
- Concurrencia y validación: `STALE_REVISION`, `EXPECTED_REVISION_REQUIRED`, `INVALID_BATCH`, `INVALID_ENTITY`, `INVALID_AGGREGATE`, `INVALID_TRANSITION`.
- Almacén: `CORRUPT_RECORD`, `CORRUPT_STORE`, `UNSUPPORTED_STORE_SCHEMA`, `STORE_CLOSED`, `STORE_ERROR`.
- Runs: `RUN_NOT_FOUND`, `RUN_ALREADY_EXISTS`, `RUN_STALE_REVISION`, `RUN_INPUT_MISMATCH`, `INVALID_RUN_STATE`, `INVALID_RUN_RECORD`.
- Referencias de extracción/verificación: `REFERENCE_MISMATCH` para referencias ausentes, cruzadas, obsoletas o con digest distinto.
- Evaluación y juicios: `GOVERNANCE_DENIED` y `SPLIT_ACCESS_DENIED` para actores sin permiso, consentimiento ausente o test confirmatorio sin apertura previa; además de `STALE_REVISION`, `DUPLICATE_ENTITY`, `ENTITY_NOT_FOUND`, `PROJECT_MISMATCH` y `CORRUPT_RECORD` en sus tablas append-only.

## Migraciones, integridad y recuperación

- La versión física actual del árbol es `17` (migraciones `0001` a `0017`). La migración `0002` añade `evidence_assessments` y `gap_suggestions`; `0003` añade `normalization_runs` append-only con índice por proyecto/secuencia; `0014` añade los artefactos de juicios, etiquetas y reportes de CAI-18; `0015` añade los artefactos de inferencia y el vínculo de apertura de test de CAI-19; `0016` indexa las consultas locales de artefactos de evaluación; `0017` añade consentimientos, artefactos y revisiones de datos de entrenamiento. `store_meta` registra `physical_schema_version`, nombre y fecha de aplicación por migración. Una tabla `normalization_runs` vacía no altera el digest de estado de un almacén v2.
- CAI-22 reutiliza `RunStore`: el run `post-training-mock` es hijo de un `training-export` completado y conserva hashes, configuración, política, modelo base y semilla. Una referencia inmutable en `training_artifacts` conserva la configuración y se confirma en la misma transacción que el run. No añade tabla ni migración; una salida `mock-training-result` no representa pesos entrenados ni un `EvalRun`.
- Abrir un almacén aplica solo migraciones pendientes dentro de una transacción. Reabrir uno ya migrado es idempotente y no reescribe datos.
- Una versión física mayor que la soportada produce `UNSUPPORTED_STORE_SCHEMA`. Tablas sin versión registrada, versión no entera o negativa, o fallo al aplicar migraciones producen `CORRUPT_STORE`.
- Cada lectura verifica payload, digest, decodificación estricta, `record_type`, identidad de fila y recanonicalización; una alteración produce `CORRUPT_RECORD`.
- Cada commit es una transacción `BEGIN IMMEDIATE`: entidades, eventos y avance de revisión se confirman juntos. Un error intermedio revierte todo (`STORE_ERROR` si lo provoca SQLite).
- Para backup se debe cerrar el almacén o usar la API de backup de SQLite; no copiar el archivo con transacciones abiertas. Al reabrir tras una interrupción, SQLite descarta transacciones no confirmadas.
- Las migraciones físicas no cambian la semántica de los JSON v1. Un cambio de contrato de entidades requiere versión de esquema y lote explícito.

## Límites

- Persistir `SourceRecord`, `DocumentRevision` o `EvidenceSpan` no verifica permisos de uso ni que el extracto coincida con la revisión documental real. La verificación documental pertenece a CAI-03.
- Persistir un `ConstitutionDraft` no lo ratifica ni crea una release. La ratificación exige la operación gobernada `ratify` de CAI-12.
- `ReviewDecision` se conserva con eventos y CAS. En proyectos con política ejecutable, CAI-10 comprueba roles seleccionados localmente; no autentica a la persona ni protege el archivo SQLite frente a acceso directo.
- Hay CLI constitucional local; no hay Task API, YAML común de tareas, tracker experimental ni BeaverDB. El puente de métricas deberá consumir estos puertos más adelante.
- Las evaluaciones y sugerencias de vacío no se incluyen en `ConstitutionSnapshot` ni aprueban candidatos; su semántica y límites están en `docs/constitution/verification.md`.
- Los runs de normalización conservan vistas, pares, clusters y reporte como un solo artefacto inmutable; no fusionan candidatos ni crean relaciones normativas. Ver `docs/constitution/normalization.md`.
- Los juicios, comparaciones A/B, etiquetas y reportes de CAI-18 son append-only y no forman parte de `ConstitutionSnapshot` ni modifican autoridad o releases. Ver `docs/constitution/judging.md`.

## Análisis de conflictos CAI-09

La migración física `0004` añade `conflict_runs`, artefactos inmutables confirmados con sus registros sospechados mediante un lote y CAS de digest; `0005` añade evaluaciones de testigos append-only con referencias al análisis. El run completado referencia el digest del artefacto; las limitaciones y recuperación están en `conflicts.md`.

## Gobernanza local CAI-10

La migración física `0006` añade políticas, cola, eventos y artefactos editoriales con CAS. En proyectos gobernados la API de persistencia bloquea escrituras normativas directas; la autorización local y sus límites están en `governance.md`.

## Síntesis CAI-11

La migración `0007` añade composiciones e informes intrínsecos inmutables. La escritura utiliza CAS y transacción junto con el borrador; las referencias y digests se comprueban al persistir. Las decisiones gobernadas de validación requieren un informe vigente sin bloqueadores. Ver `synthesis.md` para las reglas y límites.

## Releases CAI-12

La migración `0008` añade releases y ratificaciones inmutables, eventos, vínculo de política y puntero activo versionado. La ratificación y activación se confirman en una sola transacción CAS; el historial no se reescribe. Los detalles de comprobación, exportación y límites están en `releases.md`.

## Preferencias CAI-13

La migración `0009` añade pares, anotaciones, cambios de consentimiento y manifiestos append-only con CAS. El digest de proyecto incorpora las filas nuevas; los almacenes sin preferencias conservan su digest previo. El acceso por finalidad y split está en `preferences.md`; SQLite sigue siendo almacenamiento local sin cifrado.

La migración física `0010` añade generaciones y experimentos ICAI congelados, aperturas únicas de test y resultados append-only. Estas filas participan en el digest de estado y usan CAS. Un fallo después de registrar la apertura consume test para ese experimento; las transiciones de RunStore son separadas de la escritura del artefacto. Ver [ICAI](icai.md).

La migración física `0011` registra permisos de finalidad de declaraciones, artefactos GCAI, aperturas confirmatorias y vínculos de candidatos. Sus digests participan en el estado CAS; los vínculos y candidatos se escriben en la misma transacción. Un protocolo consumido no reabre test tras un fallo. Ver [GCAI](gcai.md).

La migración física `0012` añade preguntas, pools, rondas y eventos de aprendizaje activo al digest del estado. El cierre de una tarea con una nueva anotación de preferencias se realiza en una sola transacción; un pool histórico requiere regeneración. Ver [aprendizaje activo](active-learning.md).

La migración física `0013` añade artefactos y revisiones de evaluación, además de aperturas confirmatorias append-only; forman parte del digest CAS. El test se marca como expuesto antes de leerlo y una apertura fallida no se reutiliza. Ver [casos de evaluación](evaluation-cases.md).


## Juicios, calibración y reportes CAI-18

La migración física `0014` añade `judgment_runs`, `principle_judgments`, `ab_comparisons`, `human_calibration_labels` y `judgment_reports`, todas con JSON canónico, digest SHA-256, clave por `project_id` y CAS. `append_judgment_result` confirma el manifiesto del run y el artefacto en una única transacción, de modo que una salida duplicada o inválida no deja un manifiesto de juicio huérfano en `judgment_runs`. Las filas nuevas se incorporan al digest de estado solo cuando existen; los almacenes sin juicios conservan su digest previo. La lectura por proyecto y la validación de referencias son responsabilidad del servicio de evaluación; los detalles de permisos, separación de splits, proveedor local opt-in, métricas y calibración están en [juicios](judging.md).


## Migración 0019 (CAI-24)

`0019` añade `module_artifacts(project_id, artifact_type, artifact_id, subject_id, sequence, canonical_json, digest_sha256)` con índices por tipo y asunto para manifiestos de módulo, políticas/reglas/vistas de composición, enlaces de borrador, variantes idiomáticas, protocolos y reportes de evaluación. Es append-only, usa CAS del proyecto y participa en el digest de estado solo cuando hay filas. La guardia de `apply_migrations` falla cerrada (`CORRUPT_STORE`) si una base con versión física registrada carece del nombre de una migración intermedia ya presente en el código; esto evita saltos silenciosos al integrar `0017` (CAI-21) y `0018` (CAI-23) antes de `0019`. Ver `docs/constitution/modules.md`.
