# Estado de implementación constitucional

- **Actualizado:** 23 de diciembre de 2026
- **Referencia:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §17 y `plans/`.

| Lote | Estado | Evidencia | Siguiente paso |
|---|---|---|---|
| CAI-00 — Reconocimiento e integración del fork | `done` | `docs/constitution/integration-map.md` y `docs/constitution/adr/0001-constitutional-integration.md`; baseline ejecutado con Python 3.13.12 y `uv lock --check`; sin cambios de código ni dependencias. | Revisión de asuntos abiertos por el mantenedor; no bloquea CAI-01. |
| CAI-01 — Núcleo del IR | `done` | `mason/contracts/` (contratos compartidos y canonicalización), `mason/constitution/core/` (entidades, validación, transiciones, diagnósticos y serialización), `tests/contracts/` y `tests/constitution/`, y `docs/constitution/core-schema-v1.md`. 36 pruebas `unittest` en verde con Python 3.13.12; sin cambios de CLI ni dependencias. | Revisar el estado y pasar a CAI-02 (repositorio/estados) cuando el mantenedor lo indique. |
| CAI-02 — Repositorio, estados y RunStore | `done` | `mason/constitution/persistence/` (puertos, SQLite, migración inicial, errores y run manifiesto), `tests/constitution/test_persistence.py`, `docs/constitution/adr/0002-constitutional-persistence.md` y `docs/constitution/persistence.md`. 54 pruebas `unittest` en verde con Python 3.13.12 (36 previas + 18 nuevas); sin cambios de CLI ni dependencias. | Continuar con el siguiente lote según `plans/`; integrar tracker/Task API cuando existan y mantener la verificación documental en CAI-03. |
| CAI-03 — Fuentes y evidencias | `implementado con límites` | `mason/constitution/sources/`, `tests/constitution/test_sources.py` y `docs/constitution/sources.md`. Entrada UTF-8, lector documental, inventario y verificación con CAS. | Integrar y probar el adaptador real cuando exista `mason.data`; definir vigencia de permisos y retención. |

## Evidencia de CAI-01

- Paquetes nuevos: `mason.contracts` (`SourceRecord`, `DocumentRevision`, `EvidenceSpan`, `SourcePermission`, JSON canónico, parser estricto y SHA-256) y `mason.constitution.core` (`ConstitutionProject`, `Candidate`, `PrincipleRevision`, `Relation`, `ConflictRecord`, `ReviewDecision`, `ConstitutionDraft`, `Diagnostic`, validación de snapshot/transiciones/linaje y API de serialización).
- Pruebas: `PYTHONPATH=. <python3.13> -m unittest discover -s tests -t . -v` → 36 pruebas, todas OK.
- Cobertura verificada: round-trip de todos los tipos; rechazo de enums/tipos/estados/IDs/timestamps/hashes/offsets inválidos; referencias internas inexistentes y revisiones incoherentes; transiciones imposibles; igual contenido ⇒ mismo digest; cambio semántico/orden de lista ⇒ digest distinto; texto Unicode distinto no se normaliza; `Candidate` y `Draft` no se serializan como releases; importación ligera sin `torch`, `transformers`, `peft`, `llama_cpp`, `unsloth`, `mason.cli` ni `mason.data`, con red bloqueada.
- `mason.contracts` no importa `mason.constitution` ni `mason.data`; la dirección comprobada es `mason.constitution -> mason.contracts -> stdlib`.
- No se modificaron `mason/cli.py`, `pyproject.toml` ni `uv.lock`; no se instalaron dependencias ni se descargaron modelos.

## Evidencia de CAI-02

- Backend: SQLite de biblioteca estándar; BeaverDB descartado tras evaluar el lock (`beaver-db==1.0.0`), el checkout local (`2.4.1`) y su falta de CAS/versionado de dominio, inmutabilidad estructural y migraciones de dominio, con API asíncrona y dependencias extra. Decisión y consecuencias en `docs/constitution/adr/0002-constitutional-persistence.md`.
- Paquete nuevo: `mason/constitution/persistence/` con `errors.py`, `ports.py`, `runs.py`, `sqlite.py`, `migrations/__init__.py`, `migrations/m0001_initial.py` e `__init__.py`. Implementa `ConstitutionRepository`, `RunStore` y `PersistenceStore` con transacciones atómicas, CAS por revisión o digest, validación de agregados/transiciones, aislamiento por `project_id`, entidades inmutables append-only, eventos de secuencia estable y runs con reanudación condicionada por digests.
- Pruebas: `PYTHONPATH=. <python3.13> -m unittest discover -s tests -t . -v` → 54 pruebas, todas OK (36 de CAI-01/contratos + 18 de persistencia). También en verde con `-W error::ResourceWarning`.
- Cobertura verificada: crear/confirmar/cerrar/reabrir conservando bytes canónicos, digests, eventos y snapshot válido; Unicode sin normalizar; CAS por revisión y digest con un solo ganador y `STALE_REVISION`; aislamiento entre proyectos en lecturas, escrituras, snapshots y runs; rollback atómico ante fallo entre entidad y evento; migraciones idempotentes, versión futura `UNSUPPORTED_STORE_SCHEMA`, esquema sin versión `CORRUPT_STORE` y payload/digest alterados `CORRUPT_RECORD`; inmutabilidad, duplicados, transiciones válidas/inválidas, lote vacío y store cerrado; ciclo completo de run con pausa/reanudación, `RUN_INPUT_MISMATCH`, `RUN_STALE_REVISION`, filtros, ausencia de secretos y rechazo de campos extra; importación ligera de `mason.constitution.persistence` sin `torch`, `transformers`, `peft`, `llama_cpp`, `unsloth`, `mason.cli`, `mason.data` ni BeaverDB, con red bloqueada.
- Documentación: `docs/constitution/adr/0002-constitutional-persistence.md` y `docs/constitution/persistence.md` (API, errores, migraciones, backup/recuperación y límites). No se modificaron `mason/cli.py`, `pyproject.toml` ni `uv.lock`; no se instalaron dependencias ni se descargaron modelos; `uv lock --check` sigue correcto.

## Baseline registrado de CAI-00 (referencia)

- `uv lock --check`: correcto; 109 paquetes resueltos con CPython 3.13.12.
- Compilación de los 5 módulos previos de `mason/`: correcta con Python 3.13.12.
- `import mason`: correcto; `__version__ = "0.1.0"`.
- `import mason.cli`: bloqueado en este entorno por ausencia de `typer` (no se instalaron dependencias pesadas).

## Límites actuales

- La persistencia de CAI-02 es local (SQLite) y cubre proyectos, entidades v1, eventos, fuentes/revisiones/spans y runs; no hay integración con CLI, tracker, Task API ni YAML, ni sincronización remota.
- No hay adaptador real de `DocumentIR`; CAI-03 verifica spans mediante un lector documental explícito, cuya integridad y disponibilidad son responsabilidad del adaptador. Persistir directamente un span no demuestra permiso ni verificidad.
- No hay proveedores, evaluación, compilación, ratificación, CLI constitucional ni `mason run`; `Task API` y YAML común siguen sin definirse. Persistir un borrador no lo convierte en release ratificada.
- No hay autorización de actores/roles para `ReviewDecision` (CAI-10); CAI-02 conserva eventos y aplica CAS.
- Las decisiones que exceden estos lotes (empaquetado global, proveedor real, política de autoridad/roles, integración con tracker) quedan registradas en ADR-0001/ADR-0002 y requieren lote o aprobación posterior.
