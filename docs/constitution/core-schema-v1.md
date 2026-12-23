# Esquema v1 del núcleo constitucional y contratos compartidos (CAI-01)

- **Estado del lote:** CAI-01 ejecutado.
- **Alcance:** tipos de dominio, contratos neutrales con Data Curation, validación local/estructural, transiciones declaradas, JSON canónico y digest SHA-256 en memoria. No incluye persistencia, CLI, Task API, proveedores ni verificación textual contra `DocumentIR`.
- **Fuentes de decisión:** `MASON_CONSTITUTIONAL_AI_SPEC.md` (§3.1, §4–5, §16–17), `CORPUS_PIPELINE_SPEC.md` §3.3, `docs/constitution/adr/0001-constitutional-integration.md` y `plans/cai-01-nucleo-ir.md`.

## 1. Paquetes y dirección de imports

```text
mason.constitution ──> mason.contracts ──> biblioteca estándar
```

- `mason/contracts/`: `errors.py` (`ContractError`), `validation.py` (validadores comunes y lectores JSON estrictos), `canonical.py` (JSON canónico, parser estricto y SHA-256), `models.py` (`SourceRecord`, `DocumentRevision`, `EvidenceSpan`, `SourcePermission` y enums). No importa `mason.data`, `mason.constitution`, la CLI ni bibliotecas de modelos.
- `mason/constitution/core/`: `models.py` (entidades inmutables y enums), `validation.py` (transiciones, linaje y validación de snapshot), `serialization.py` (JSON canónico y carga estricta), `diagnostics.py` (códigos, diagnósticos y `ValidationError`) y `fields.py` (validación de campos y parseo JSON).
- No se modificó `mason/cli.py`, `pyproject.toml` ni `uv.lock`; no hay dependencias nuevas.

## 2. Reglas comunes del esquema

### 2.1 Envoltorio y versionado

Todos los objetos serializados incluyen:

- `schema_version`: versión del esquema de interpolación/serialización. En v1 es exactamente `"1.0"`. Una versión desconocida se rechaza con `UNSUPPORTED_SCHEMA_VERSION`.
- `record_type`: discriminador estable de la entidad (por ejemplo `source_record`, `principle_revision`, `constitution_draft`). Un valor que no coincide con la clase esperada se rechaza con `RECORD_TYPE_MISMATCH`.

La deserialización en `1.0` es estricta: el conjunto de campos debe ser exactamente el del esquema. Faltantes producen `MISSING_FIELD`; campos desconocidos producen `UNKNOWN_FIELD`. No se aceptan campos extra que pudieran cambiar el significado. Los campos opcionales se emiten siempre como `null` cuando no tienen valor.

`DocumentRevision` distingue `schema_version` (envoltorio v1 de este contrato) de `ir_schema_version` (versión del futuro `DocumentIR` que describe el derivado). Ambas tienen validación estructural independiente.

### 2.2 Identificadores, hashes, fechas e idiomas

- IDs (`*_id`, revisiones, actores, locales): `[A-Za-z0-9][A-Za-z0-9._:-]{0,127}` (máximo 128 caracteres, sin espacios ni controles).
- Hashes SHA-256: exactamente 64 caracteres hexadecimales en minúscula.
- Timestamps semánticos (`timestamp_utc`, `decided_at`): formato UTC estricto `YYYY-MM-DDTHH:MM:SSZ` o con fracción de 1 a 6 dígitos (`YYYY-MM-DDTHH:MM:SS.ffffffZ`). No se convierten ni normalizan zonas horarias.
- Fechas documentales (`document_date`): `YYYY-MM-DD`.
- Idiomas: etiqueta tipo BCP-47 simple `^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$`.
- Versiones de política/IR: números separados por puntos, por ejemplo `1.0`.
- Texto normativo y metadatos textuales: tipo `str`, no vacío ni solo espacios, sin caracteres de control C0 salvo tabulador/salto de línea permitidos por `require_text`, y con límites documentados por campo. El texto se almacena tal cual, sin normalización Unicode.

### 2.3 Enums, nulos y listas

- Los campos normativos usan enums de Python con valores `snake_case`; no se usa `Any` ni se coercionan cadenas a enums en constructores. En JSON, los enums se leen desde su valor de cadena exacto; un valor desconocido produce `INVALID_ENUM`.
- Los campos opcionales usan `None` explícito. La ausencia de un dato no se interpreta como autorización ni como valor normativo.
- Las secuencias del dominio son tuplas inmutables y se serializan como arrays JSON preservando su orden declarado. El orden es semántico en listas como condiciones, excepciones, manifiesto de borrador, cambios y permisos; cambiar el orden cambia los bytes canónicos y el digest. No hay colecciones `set` en el esquema.
- Las entidades son `dataclass` congeladas (`frozen=True, kw_only=True, slots=True`); editar un principio crea una revisión nueva, nunca muta la anterior.

## 3. Contratos compartidos (`mason.contracts`)

### 3.1 `SourcePermission`

Campos:

| Campo | Tipo | Regla |
|---|---|---|
| `purpose` | `PermissionPurpose` | `knowledge`, `constitutional_sources`, `training`, `evaluation`. |
| `status` | `PermissionStatus` | `allowed`, `denied`, `review_required`, `unknown`. Default del enum: no hay default de política en la entidad. |
| `scope` | `str \| None` | Token opcional de alcance. |
| `decided_at` | `str \| None` | Timestamp UTC opcional. |
| `decided_by` | `str \| None` | Token opcional del actor/decisión. |
| `allow_remote_processing` | `bool` | Independiente, `False` por defecto. `True` requiere `status == allowed`; en otro caso se rechaza con `INVALID_STATE`. |

Un permiso desconocido no es autorización. La autoridad normativa no se almacena aquí ni en `SourceRecord`.

### 3.2 `SourceRecord`

Campos obligatorios: `project_id`, `source_id`, `source_revision`, `source_type` (token), `source_sha256`.

Campos opcionales: `document_id`, `title`, `author_or_entity`, `document_date`, `sanitized_uri`, `derived_sha256`, `language`, `scope`, `license`, `permissions`, `status`, `diagnostic_codes`.

Reglas locales:

- `permissions` es una tupla de `SourcePermission`; no puede haber dos permisos con el mismo `purpose` (`DUPLICATE_ITEM`).
- `status` usa `SourceStatus`: `registered`, `review_required`, `accepted`, `rejected`, `unavailable`; por defecto `registered`.
- `diagnostic_codes` usa códigos `UPPER_SNAKE_CASE` únicos.
- `sanitized_uri` debe ser una referencia sin espacios ni controles; la sanitización de contenido es responsabilidad del productor (Data Curation).
- No contiene campos de autoridad, vigencia o aprobación normativa; esas dimensiones pertenecen exclusivamente a `mason.constitution`.

### 3.3 `DocumentRevision`

Campos obligatorios: `document_id`, `revision_id`, `source_id`, `source_revision`, `source_sha256`, `derived_sha256`, `extractor_name`, `extractor_version`, `ir_schema_version` (default `"1.0"`).

Campos opcionales: `config_sha256`, `run_id`, `parent_revision_id`, `storage_ref`.

Reglas locales: hashes bien formados; `parent_revision_id != revision_id` (`INVALID_STATE`); `storage_ref` es una referencia sin espacios ni controles. Un cambio de revisión o de normalización produce una revisión nueva; no reescribe la anterior.

### 3.4 `EvidenceSpan`

Campos obligatorios: `span_id`, `source_id`, `source_revision`, `document_id`, `revision_id`, `derived_sha256`, `block_id`, `offset_start`, `offset_end`, `excerpt_sha256`.

Campos opcionales: `excerpt`, `coverage` (`full_block`, `partial_block`, `unknown`; por defecto `unknown`), `page`, `section`, `locator`.

Reglas locales:

- `offset_start >= 0` y `offset_end > offset_start`; enteros estrictos (un booleano no es entero válido). Los offsets son índices de puntos de código Unicode del texto exacto del bloque normalizado, base 0 y fin exclusivo; nunca bytes UTF-8 ni índices de Markdown renderizado.
- `page`, si existe, es 1-based (`>= 1`).
- Si `excerpt` está presente: su longitud en puntos de código debe ser exactamente `offset_end - offset_start` (`OFFSET_LENGTH_MISMATCH`) y `excerpt_sha256` debe coincidir con el SHA-256 de sus bytes UTF-8 exactos (`EXCERPT_HASH_MISMATCH`). Esto es una comprobación de consistencia local del objeto, no una verificación contra `DocumentIR`.
- Si `excerpt` es `None`, el span es una referencia estructuralmente válida pero no verificada; `coverage` por defecto es `unknown`. CAI-03 resolverá el texto y comprobará el excerpt contra la revisión real de `DocumentIR`.

### 3.5 Canonicalización compartida

`mason.contracts` expone:

- `canonical_json_text(value)`, `canonical_json_bytes(value)`, `canonical_sha256(value)`.
- `parse_json(raw)`, `parse_json_object(raw)` (parser estricto).
- `sha256_bytes(data)`, `exact_text_sha256(text)`.

Formato canónico:

1. Objetos JSON con claves ordenadas por punto de código Unicode; listas y tuplas conservadas en su orden.
2. Separadores compactos `,` y `:`; `ensure_ascii=False`; bytes UTF-8.
3. Se admiten `null`, booleanos, enteros, flotantes finitos, cadenas, listas y objetos con claves de cadena. Se rechazan `NaN`, `Infinity`, `-Infinity`, tipos no admitidos, claves no cadena y surrogates Unicode inválidos (`NON_FINITE_NUMBER`, `UNSUPPORTED_JSON_TYPE`, `INVALID_JSON_KEY`, `INVALID_UNICODE`).
4. No se aplica NFC, NFD ni ninguna transformación Unicode al texto almacenado.
5. El parser de entrada rechaza claves duplicadas, constantes `NaN`/`Infinity`, UTF-8 inválido, BOM y raíces que no sean objeto cuando se espera una entidad.
6. El digest es SHA-256 en hexadecimal minúscula sobre los bytes UTF-8 del JSON canónico. Incluye `schema_version`, `record_type` y todos los campos con significado. No existe un campo `digest` almacenado que excluir; no se excluyen timestamps semánticos ni decisiones.

## 4. Núcleo constitucional (`mason.constitution`)

### 4.1 Tipos de apoyo

- `PolicyReference`: `policy_id`, `version`, `digest_sha256` opcional. Referencia versionada de política; no asigna autoridad por sí misma.
- `Scope`: `profiles`, `domains` (tuplas de tokens únicos, orden preservado). Debe declarar al menos un perfil o dominio.
- `Origin`: `kind` (`document_explicit`, `document_implicit`, `value_induction`, `participant_proposal`, `feedback`, `import`, `other`), `evidence_span_ids`, `feedback_ids`, `generator_run_id` opcional. Los IDs de evidencia/feedback se validan estructuralmente; no se resuelven en CAI-01.
- `DraftRevisionRef`: `principle_id`, `revision_id`.
- `Diagnostic`: `code`, `message`, `severity` (`error`, `warning`, `info`), `target_type`, `target_id`, `field` opcionales. Códigos `UPPER_SNAKE_CASE`; no debe incluir datos sensibles innecesarios (el núcleo no incluye el texto fuente en diagnósticos de validación).

### 4.2 Entidades principales

| Entidad | Campos y reglas locales |
|---|---|
| `ConstitutionProject` | `project_id`, `name`, `purpose`, `target_profile` (`general`, `domain`, `hybrid`), `scope`, `languages` (al menos uno, únicos), `authority_policy`, `ratification_policy`, `config_ref` (`PolicyReference`), `actors` (tokens únicos opcionales). No asigna autoridad moral ni valores por defecto. |
| `PrincipleIdentity` | `principle_id`, `project_id`, `display_label` y `display_title` opcionales. La identidad conceptual es `principle_id`; etiquetas y título son presentación y no la sustituyen. |
| `Candidate` | `candidate_id`, `project_id`, `origin`, `suggested_statement`, `suggested_type`/`suggested_modality` opcionales, `rationale` opcional, `diagnostics` (códigos únicos), `status` (`proposed`, `under_review`, `approved`, `rejected`, `needs_revision`, `deferred`; por defecto `proposed`). No es una norma ni una release. |
| `PrincipleRevision` | `principle_id`, `revision_id`, `project_id`, `parent_revision_id` opcional (no igual a `revision_id`), `label`/`title` opcionales, `text`, `rationale`, `type` (`ContentType`), `modality` (`Modality`), `language`, `scope`, `conditions`, `exceptions` (prosa ordenada), `origin`, `authority_ref` opcional (sin valor por defecto), `review_status`, `deliberation_status` (`settled`, `contested`, `underdetermined`; por defecto `underdetermined`), `review_decision_ids`, `risk_tags`, `dispute_flags`. Inmutable; una corrección crea otra revisión con `parent_revision_id`. |
| `Relation` | `relation_id`, `project_id`, `from_revision_id`, `to_revision_id` (distintos), `kind` (`equivalent_to`, `refines`, `supports`, `conflicts_with`, `overrides`, `depends_on`, `exception_to`, `derived_from`, `supersedes`, `defines`, `exemplifies`), `status` (`proposed`, `active`, `rejected`, `obsolete`; por defecto `proposed`), `scope` opcional, `condition` opcional, `evidence_span_ids`, `supporting_analysis_id`, `supporting_decision_id`, `conflict_record_id`. |
| `ConflictRecord` | `conflict_id`, `project_id`, `revision_ids` (al menos dos, únicos), `kind` (`direct_contradiction`, `authority_collision`, `conditional_coapplication`, `incompatible_exception`, `dependency_cycle`, `ambiguity`, `value_tension`, `missing_metaprinciple`), `severity` (`low`, `medium`, `high`, `critical`), `applicability`, `witness_condition`, `uncertainty_notes`, `options`, `status` (`suspected`, `confirmed`, `dismissed`, `open`, `resolved`, `deferred`; por defecto `suspected`), `resolution_summary`, `resolution_decision_ids`, `test_case_ids`. `resolved` exige `resolution_summary`; no `resolved` no lo admite. No resuelve automáticamente. |
| `ReviewDecision` | Evento: `event_id`, `project_id`, `actor_id`, `actor_role` (token definido por la política del proyecto, no enum fijo), `timestamp_utc`, `target_type` (`source`, `project`, `candidate`, `principle_revision`, `relation`, `conflict`, `draft`), `target_id`, `action` (`approve`, `reject`, `defer`, `request_revision`, `modify`, `merge`, `split`, `assign_authority`, `resolve_conflict`, `validate_draft`), `justification`, `expected_revision_id` opcional, `changes` (descripciones textuales ordenadas), `parent_event_id` opcional (no igual a `event_id`), `policy_ref` opcional. Solo modela el evento; no autoriza ni escribe transaccionalmente. |
| `ConstitutionDraft` | `draft_id`, `project_id`, manifiesto `manifest` de `DraftRevisionRef` (sin principio o revisión duplicados), `policy_ref`, `status` (`working`, `reviewable`, `validated`, `ready_for_ratification`, `blocked`; por defecto `working`), `parent_release_id` opcional (referencia externa), `decision_ids`. `validated`/`ready_for_ratification` exigen manifiesto no vacío. No existe estado `ratified` ni campos de release. |

`ContentType` cubre `purpose`, `role`, `value`, `behavioral_principle`, `hard_constraint`, `domain_rule`, `meta_principle`, `definition`, `context`, `example`. `Modality` cubre `obligation`, `prohibition`, `permission`, `preference`, `guidance`. Tipo, modalidad, severidad y autoridad son dimensiones separadas.

### 4.3 Validación de referencias en un snapshot

`ConstitutionSnapshot` agrupa `project`, `principles`, `candidates`, `revisions`, `relations`, `conflicts`, `decisions` y `drafts`. `validate_snapshot(snapshot)` devuelve una tupla de `Diagnostic`; `assert_valid_snapshot(snapshot)` lanza `ValidationError` si hay errores.

Comprueba:

- Todos los objetos internos pertenecen al `project_id` del snapshot (`PROJECT_MISMATCH`).
- Identificadores únicos por tipo (`DUPLICATE_ITEM`).
- Cada `PrincipleRevision` referencia una `PrincipleIdentity` existente, su `parent_revision_id` existe, pertenece al mismo `principle_id` y no forma ciclos (`MISSING_REFERENCE`, `REVISION_MISMATCH`, `INVALID_STATE`).
- Extremos de `Relation`, revisiones de `ConflictRecord`, destinos de `ReviewDecision`, eventos padre y decisiones de revisión de principios/relaciones/conflictos/borradores existen y apuntan al objeto correcto (`MISSING_REFERENCE`, `REVISION_MISMATCH`).
- Una relación `conflicts_with` referencia un `ConflictRecord` cuyas revisiones incluyen ambos extremos.
- Una decisión sobre `principle_revision` con `expected_revision_id` debe hacerlo coincidir con `target_id`.
- El manifiesto de un borrador referencia revisiones existentes del principio indicado; sus decisiones existen y apuntan al borrador.

Validadores de transición puros (`validate_candidate_transition`, `validate_conflict_transition`, `validate_draft_transition`) devuelven `INVALID_TRANSITION` si el par no está permitido. `validate_revision_lineage(parent, child)` comprueba coherencia de linaje entre dos revisiones.

### 4.4 Lo que CAI-01 no valida ni promete

- No resuelve ni verifica texto de `EvidenceSpan` contra `DocumentIR`; una referencia de evidencia se valida como ID estructural. Si un span incluye `excerpt`, solo se comprueba su consistencia interna; si no lo incluye, queda explícitamente sin verificar (`coverage=unknown`). La verificación real es de CAI-03.
- No comprueba permisos de fuente, autoridad, vigencia, precedencia ni autorización de actores; la política es configurable y los servicios correspondientes pertenecen a lotes posteriores (CAI-02/03/10).
- No aplica transiciones ni ejecuta decisiones: solo expone las funciones de validación. No hay persistencia, CAS, migraciones, repositorio, red, proveedores ni CLI.
- Un `Candidate` o `ConstitutionDraft` no es una aprobación normativa ni una release; un `PrincipleRevision` con `review_status=approved` es una revisión inmutable, no una release ratificada.

## 5. API pública

Desde `mason.constitution`:

```python
from mason.constitution import (
    ConstitutionProject,
    content_digest,
    load_from_json,
    to_canonical_bytes,
    to_canonical_json,
    validate_snapshot,
)
```

- `to_canonical_json(entity) -> str`: JSON canónico UTF-8 con `schema_version` y `record_type`.
- `to_canonical_bytes(entity) -> bytes`: bytes UTF-8 de ese JSON.
- `content_digest(entity) -> str`: SHA-256 hexadecimal minúscula del JSON canónico.
- `load_from_json(cls, raw) -> Entity`: parser estricto y construcción validada; versión/ campos desconocidos fallan explícitamente.
- `load_from_dict(cls, data) -> Entity`: misma validación desde un mapeo.
- Cada entidad ofrece `to_dict()` y `from_dict(data)`.

Desde `mason.contracts` se exponen las primitivas canónicas y los cuatro contratos compartidos. El digest de una entidad puede calcularse con `canonical_sha256(entity.to_dict())` o, dentro de `mason.constitution`, con `content_digest(entity)`.

## 6. Compatibilidad y límites abiertos

- Cualquier campo nuevo o cambio de semántica requiere nueva versión de esquema y una estrategia explícita de lectura/migración; `1.0` no acepta extensiones silenciosas.
- `mason.contracts` no importa `mason.constitution` ni `mason.data`; las pruebas de importación comprueban que `mason.constitution` y `mason.contracts` no cargan `torch`, `transformers`, `peft`, `llama_cpp`, `unsloth` ni `mason.cli`.
- El contrato con `DocumentIR` y la verificación textual exacta se adaptarán en CAI-03; cualquier ampliación de `mason.contracts` debe mantener la compatibilidad y no duplicar tipos.
- Quedan abiertos los asuntos registrados en ADR-0001: evaluación de persistencia (CAI-02), proveedores/`lingo-ai` (CAI-04), Task API/YAML común, política de autoridad/roles y empaquetado global.

### Candidate 1.1 (CAI-05)

`Candidate` admite opcionalmente la versión `1.1`, con `suggested_scope` (texto o null), y listas de texto `conditions`, `exceptions` y `doubts`. La versión predeterminada sigue siendo `1.0`: sus campos y representación canónica no cambian. Los lectores actualizados aceptan ambas versiones y rechazan campos inesperados y versiones desconocidas; los lectores antiguos no aceptarán `1.1`. SQLite almacena los registros como JSON y no necesita una migración física para estos campos. CAI-05 usa estos campos para propuestas explícitas. CAI-06 añade entidades separadas `EvidenceAssessment` y `GapSuggestion`, con migración física versión 2; la verificación semántica sigue siendo provisional y no modifica el estado del candidato. Ver `docs/constitution/verification.md`.
