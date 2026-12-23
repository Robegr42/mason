# ADR-0002: Persistencia local constitucional y RunStore sobre SQLite

- **Estado:** aceptado para CAI-02.
- **Fecha:** 22 de diciembre de 2026.
- **Lote:** CAI-02.
- **Fuentes:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §13.1–13.2 y §17; `plans/cai-02-repositorio-estados.md`; ADR-0001; `docs/constitution/core-schema-v1.md`; `pyproject.toml`; `uv.lock`; checkout local de BeaverDB.

## Contexto

CAI-01 dejó un núcleo constitucional en memoria con serialización JSON canónica y digests SHA-256 estables. CAI-02 necesita una fuente de verdad local con estas propiedades:

- escrituras atómicas de entidad, evento y avance de revisión;
- detección de escrituras obsoletas (compare-and-swap por revisión o digest);
- aislamiento estricto por `project_id` en todas las lecturas y escrituras;
- historia append-only de revisiones, decisiones y eventos, sin mutación ni borrado;
- validación del agregado resultante antes de confirmar;
- migraciones físicas versionadas, idempotentes y con fallo explícito ante esquema futuro o corrupción;
- `RunStore` con manifiestos canónicos, estados controlados, reanudación condicionada por digests y sin secretos;
- funcionamiento con Python 3.13 sin dependencias nuevas ni carga de bibliotecas de ML.

## Evaluación de BeaverDB

`pyproject.toml` declara `beaver-db>=1.0.0` y `uv.lock` fija `beaver-db==1.0.0`. La evaluación se hizo sobre el checkout local `/home/robe/Projects/beaver`, que corresponde a la versión `2.4.1` (`pyproject.toml`), y sobre la ausencia del paquete en el intérprete soportado Python 3.13.12 (`importlib.util.find_spec("beaver_db")` devuelve `None`).

Hallazgos relevantes del código inspeccionado:

1. **Ámbito y API.** BeaverDB es una base clave-valor/documental asíncrona (`AsyncBeaverDB`, `AsyncBeaverDict`, `transaction()` como contexto asíncrono). No expone un esquema relacional de dominio con claves foráneas, restricciones por entidad ni tablas de eventos/revisiones.
2. **Mutabilidad.** Las escrituras de diccionarios usan `INSERT OR REPLACE INTO __beaver_dicts__` (también en lotes). No hay control de versión esperada ni compare-and-swap nativo sobre entidades; una actualización reemplaza la fila sin exigir la versión previa. Las revisiones y decisiones inmutables tendrían que emularse a mano con convenciones de clave, sin garantía estructural.
3. **Transacciones.** Ofrece sesiones/transacciones locales (`BEGIN IMMEDIATE` en el contexto de transacción), lo cual es positivo, pero no aporta la validación de agregados, el aislamiento por proyecto ni la separación entre entidades mutables e inmutables que exige el repositorio.
4. **Migraciones.** Las migraciones de BeaverDB (`migrate.py`, comprobaciones de `user_version` en `core.py`) versionan el formato interno de 1.x/2.x y en casos de cambio de layout se niega la migración automática. No sustituyen un versionado de esquema de dominio con tablas propias y migraciones idempotentes por lote.
5. **Dependencias y ligereza.** Aunque BeaverDB devuelve JSON/Pydantic, arrastra dependencias transitivas adicionales (entre ellas `pydantic`, `numpy`, `rich`, `typer` en el lock) y su API exige gestión asíncrona; el núcleo constitucional debe seguir importable sin esas cargas y sin modificar `pyproject.toml`/`uv.lock` en CAI-02.
6. **Versión disponible.** El lock y el checkout local no coinciden (1.0.0 frente a 2.4.1), y el paquete no está instalado en el Python 3.13.12 de verificación. Adoptarlo requeriría resolver una dependencia y una migración de versión ajenas al alcance del lote.

Conclusión: BeaverDB no satisface de forma verificable los invariantes de transacción + CAS + integridad relacional + inmutabilidad + migraciones de dominio de CAI-02. Usarlo exigiría reimplementar esas garantías fuera de él y añadir dependencias no justificadas. El tracker experimental de Mason tampoco existe todavía en el checkout; no se crea un segundo tracker.

## Decisión

1. **Backend:** se usa `sqlite3` de la biblioteca estándar de Python, con una conexión local por instancia de `SQLiteStore` y `PRAGMA foreign_keys = ON`, detrás de los puertos `ConstitutionRepository`, `RunStore` y `PersistenceStore` definidos en `mason/constitution/persistence/ports.py`.
2. **Fuente de verdad:** un archivo SQLite local por almacén es la única fuente de verdad de proyectos, entidades constitucionales, fuentes/revisiones/spans contractuales, eventos y runs. No se mantiene una segunda copia en BeaverDB, archivos JSON ni tracker. El puente de métricas al futuro tracker de Mason queda pospuesto y deberá leer desde estos puertos, no crear estado paralelo.
3. **Paquete:** la implementación vive en `mason/constitution/persistence/`, sin modificar `mason/cli.py`, `pyproject.toml`, `uv.lock`, YAML ni Task API. El núcleo de CAI-01 no importa la persistencia.
4. **Modelo físico:** la migración `m0001_initial` crea solo tablas necesarias: `store_meta`, `projects`, `project_events`, `sources`, `document_revisions`, `evidence_spans`, `principle_identities`, `candidates`, `principle_revisions`, `relations`, `conflicts`, `review_decisions`, `constitution_drafts` y `runs`. Todas las tablas de dominio tienen `project_id` con clave foránea a `projects` y claves primarias compuestas con `project_id`. No hay tablas vacías para preferencias, releases, evaluaciones o fases futuras.
5. **Serialización y verificación:** cada entidad se escribe como JSON canónico exacto (`to_canonical_bytes` para el núcleo y `canonical_json_bytes(to_dict())` para `mason.contracts`) con su SHA-256 en `digest_sha256`. Al leer se verifican bytes, digest, decodificación estricta, `record_type`, coincidencia de identidad y recanonicalización exacta; cualquier divergencia produce `CORRUPT_RECORD`. No se normaliza Unicode.
6. **Inmutabilidad y mutables:** `sources`, `document_revisions`, `evidence_spans`, `principle_revisions`, `review_decisions` y los eventos son append-only. Solo `principle_identities`, `candidates`, `relations`, `conflicts` y `constitution_drafts` admiten reemplazo, mediante `replace_*`, validando transiciones de estado de candidato/conflicto/borrador. Un intento de reemplazo de una entidad inmutable produce `IMMUTABLE_ENTITY`; no existe operación de borrado.
7. **Transacciones y CAS:** cada `commit` abre una transacción `BEGIN IMMEDIATE`, valida el proyecto, exige `expected_revision` o `expected_digest`, construye el snapshot resultante y ejecuta `validate_snapshot` antes de escribir. Después inserta/actualiza entidades, inserta eventos con secuencia estable y avanza la revisión con `WHERE revision = ?`. Un conflicto produce `STALE_REVISION` sin cambios parciales; un fallo de agregado produce `INVALID_AGGREGATE` sin escrituras. Reemplazar un entidad concreta no altera su historia de eventos.
8. **Aislamiento:** todas las consultas y escrituras llevan `project_id`; las claves primarias incluyen el proyecto. Un ID de otro proyecto no es encontrado (`ENTITY_NOT_FOUND`/`RUN_NOT_FOUND`), y una entidad con `project_id` distinto al destino se rechaza con `PROJECT_MISMATCH`. `DocumentRevision` y `EvidenceSpan` no tienen `project_id` propio en el contrato v1 y heredan el ámbito del proyecto del commit y de sus consultas.
9. **Migraciones:** `apply_migrations` registra `physical_schema_version` y metadatos por migración en `store_meta` dentro de una transacción. Reabrir un almacén aplica migraciones solo si su versión es mayor; una versión física futura produce `UNSUPPORTED_STORE_SCHEMA`; tablas sin versión o versión no entera producen `CORRUPT_STORE`. Una migración física no altera la semántica constitucional de los JSON v1.
10. **RunStore:** `RunRecord` es un manifiesto canónico separado de las entidades de dominio, con `run_id`, `project_id`, tipo, padre opcional, estado, timestamps UTC, digests de entrada/configuración/política, metadatos opcionales de proveedor/modelo/software/seed, salidas, diagnósticos, uso y `version` para CAS. Los estados y transiciones están explícitos; `resume_run` solo acepta `paused -> running` con los tres digests coincidentes y versión esperada opcional. El manifiesto no define campos para claves o secretos y la deserialización rechaza campos extra.
11. **Backup, recuperación y evolución:** para copias consistentes se debe cerrar el almacén o usar la API de backup de SQLite; no se debe copiar un archivo con una transacción en curso. SQLite revierte transacciones no confirmadas al reabrir tras una interrupción. Los errores de escritura se traducen a `PersistenceError` con rollback. Cualquier cambio venidero del contrato JSON de entidades requiere nueva versión de esquema y lote explícito; no se reinterpretan payloads v1 silenciosamente.

## Alternativas consideradas

| Alternativa | Motivo del descarte |
|---|---|
| BeaverDB como backend único | Sin CAS nativo, esquema relacional de dominio, inmutabilidad estructural ni migraciones de dominio; API asíncrona y dependencias extra; versión del lock no coincide con el checkout local y no está instalado en el runtime. |
| JSON/archivos planos con lock propio | Requiere implementar atomicidad, CAS, integridad referencial, lecturas consistentes y migraciones desde cero; SQLite estándar ya las ofrece y se verifica con pruebas. |
| BeaverDB + SQLite en paralelo | Crearía dos fuentes de verdad y riesgo de divergencia; ADR-0001 lo prohíbe. |
| Añadir un ORM o dependencia de persistencia | Innecesario para el alcance; añade peso y modifica empaquetado sin resolver requisitos que `sqlite3` ya cubre. |
| Incluir el tracker de Mason ahora | No existe en el checkout; CAI-02 solo deja el puerto y el manifiesto de run para una integración posterior. |

## Consecuencias

- La persistencia constitucional funciona sin dependencias nuevas ni red, usando solo la biblioteca estándar, y mantiene el núcleo importable de forma ligera.
- El repositorio y `RunStore` comparten archivo y transacciones, pero mantienen tablas y claves separadas; el run no altera la revisión constitucional del proyecto.
- La verificación cubre round-trip canónico, CAS, aislamiento, rollback atómico, migraciones, corrupción, inmutabilidad, transiciones y ciclo de runs mediante `unittest`.
- Persistir `SourceRecord`/`EvidenceSpan` o un `ConstitutionDraft` no verifica permisos/texto documental ni ratifica una release; esas responsabilidades permanecen en CAI-03, CAI-10 y lotes posteriores.

## Asuntos pendientes

1. Integración del `RunStore` y de los eventos con el tracker/Task API de Mason cuando exista; deberá consumir estos puertos sin duplicar estado.
2. Política de autorización de actores y deliberación para decisiones de revisión (CAI-10); CAI-02 solo conserva eventos y aplica CAS.
3. Estrategia operativa de backup/restauración y compactación del almacén cuando exista uso multiusuario o servidor.
4. Verificación documental real de fuentes y spans (CAI-03); la persistencia no convierte una referencia en evidencia verificada.
