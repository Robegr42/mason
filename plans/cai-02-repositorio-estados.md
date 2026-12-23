# CAI-02 — Repositorio, estados y RunStore

**Estado:** implementado y verificado (`done`)

**Fuente:** `MASON_CONSTITUTIONAL_AI_SPEC.md` §13.1–13.2 y §17; ADR-0001

**Dependencia:** CAI-01 completado

**Resultado:** persistencia local reanudable y aislada por proyecto, con eventos inmutables, control de concurrencia, migraciones y registro de ejecuciones.

## Objetivo

Persistir los objetos v1 de `mason.constitution` y `mason.contracts` sin alterar su JSON canónico. Permitir crear y leer proyectos, añadir revisiones/eventos, detectar escrituras sobre una versión obsoleta y reanudar runs con las mismas entradas. Evaluar BeaverDB antes de escoger backend; documentar fuente de verdad y eventual puente al tracker de Mason.

## Decisión de arquitectura que abre el lote

1. Inspeccionar la API y comportamiento real de `beaver-db` disponible para Python 3.13: transacciones, CAS/versión esperada, integridad referencial, aislamiento por proyecto, migraciones, lectura de eventos y manejo de errores. Una dependencia en el lock no demuestra estas capacidades.
2. Registrar una decisión breve en `docs/constitution/adr/0002-constitutional-persistence.md`. Si BeaverDB satisface los invariantes, usarlo detrás de puertos; si no, usar `sqlite3` de stdlib con transacciones y claves foráneas, manteniendo el puente de métricas como integración posterior. No crear dos fuentes de verdad.
3. Limitar el esquema físico a entidades existentes y operaciones necesarias para CAI-02. No crear tablas funcionales vacías para preferencias, releases, evaluaciones o fases futuras.

## Impacto arquitectónico y archivos previstos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/constitution/persistence/ports.py` | Protocolos `ConstitutionRepository` y `RunStore`; comandos/errores tipados, versión esperada y ámbito de proyecto. |
| Crear | `mason/constitution/persistence/sqlite.py` o adaptador BeaverDB justificado | Implementación local, migraciones, transacciones, constraints e índices. |
| Crear | `mason/constitution/persistence/migrations/` | Solo migraciones efectivamente usadas y versión de esquema físico. |
| Crear | `mason/constitution/persistence/runs.py` si hace falta | Estado y manifiesto de run; separación entre entidad de dominio y ejecución. |
| Crear | `tests/constitution/test_persistence.py` | Integración con base temporal, reinicio de proceso y fallos de escritura. |
| Crear | `docs/constitution/adr/0002-constitutional-persistence.md` y guía del repositorio | Elección de backend, fuente de verdad, migración, recuperación y límites. |
| Actualizar al ejecutar | `docs/constitution/implementation-status.md` y este plan | Evidencia real de aceptación. |

No cambiar `mason/cli.py`, Task API, configuración YAML ni dependencias globales sin una necesidad demostrada y una decisión separada.

## Contrato y pasos de ejecución

1. Revisar el schema v1, la API pública de CAI-01 y los diagnósticos existentes. Definir IDs y claves de almacenamiento con `project_id` en todas las consultas y escrituras. Nunca aceptar un ID global como sustituto del ámbito de proyecto.
2. Definir operaciones mínimas: crear/leer/listar proyectos; guardar y leer `SourceRecord`, `DocumentRevision`, `EvidenceSpan` y entidades constitucionales existentes; listar revisiones/eventos en orden estable; cargar un snapshot verificable; consultar su versión/digest; añadir con `expected_revision` o digest esperado. Rechazar mutación o borrado de revisiones y decisiones registradas.
3. Usar `to_canonical_bytes`/`load_from_json` y utilidades de `mason.contracts` para escribir y leer; verificar digest y tipo al recuperar. Decidir y documentar cómo se representan referencias externas aún no verificables. Validar el agregado antes de aceptar una escritura que cambie su coherencia.
4. Implementar transacciones atómicas: evento, objeto y avance de versión se confirman juntos. Un conflicto CAS produce `STALE_REVISION` sin modificar datos. Las lecturas de otro proyecto devuelven denegación/no encontrado sin filtrar contenido.
5. Versionar el esquema físico y ejecutar migraciones idempotentes dentro de transacción, con registro de versión y fallo explícito ante esquema más nuevo. Documentar backup, apertura tras interrupción y evolución del JSON v1; una migración física no cambia semántica constitucional silenciosamente.
6. Crear `RunStore` con `run_id`, `project_id`, tipo, parent, estado (`pending/running/paused/completed/partial/failed/cancelled`), timestamps UTC, digests de entradas/config/política, referencias de salida, proveedor/modelo cuando existan, contadores/coste/diagnósticos. Guardar claves y secretos fuera del manifiesto. Reanudar únicamente con digests coincidentes; entradas cambiadas generan otro run o fallo explícito.
7. Actualizar documentación y estado del lote. Señalar qué integración BeaverDB/tracker se comprobó y cuál se pospuso.

## Pruebas y aceptación

- Crear, cerrar, volver a abrir y leer un proyecto con objetos de CAI-01 conserva bytes canónicos, digest y orden de eventos. El snapshot cargado pasa `validate_snapshot`.
- Dos escrituras con la misma versión esperada: solo una confirma; la otra falla con `STALE_REVISION` y no deja evento ni objeto parcial.
- Proyecto A no puede leer ni escribir objetos de B, incluso con IDs coincidentes. Probar consultas y carga de snapshot.
- Una interrupción o error entre inserción de objeto y evento revierte toda la transacción; reabrir la base mantiene estado consistente.
- Migración inicial/repetida, esquema futuro incompatible y datos corruptos producen resultados explícitos, sin reinterpretación silenciosa.
- Un run pausado reanuda con mismos digests; inputs cambiados no reutilizan checkpoint. `RunStore` conserva estado parcial y no registra secretos.
- Ejecutar con Python 3.13 y `unittest`, junto con las 36 pruebas base de CAI-01. Importar `mason.constitution` sigue sin cargar bibliotecas de ML ni abrir red.

## Riesgos y límites

- BeaverDB puede no ofrecer CAS o transacciones requeridas; la evaluación decide el backend, no la preferencia declarada en `pyproject.toml`.
- El núcleo ya modela `ReviewDecision` pero no autoriza actores. CAI-02 conserva eventos y verifica versión esperada; la política completa de roles/deliberación queda para CAI-10.
- Las fuentes y spans pueden almacenarse estructuralmente, pero CAI-03 verificará permisos y texto contra revisiones documentales. No marcar evidencia como verificada por haberla persistido.
- Persistir un `ConstitutionDraft` no lo convierte en release ratificada. No crear `ratify` en este lote.

## Criterio de terminado

El backend elegido y su ADR están documentados; creación, lectura, reanudación, aislamiento, CAS, migración y recuperación atómica pasan pruebas reproducibles. Los límites frente a tracker, autoridad y verificación documental permanecen explícitos.

## Estado de ejecución y evidencia (CAI-02)

- **Backend:** `sqlite3` de stdlib en `mason/constitution/persistence/sqlite.py`. BeaverDB evaluado y descartado en `docs/constitution/adr/0002-constitutional-persistence.md`: lock `1.0.0` frente a checkout local `2.4.1`, no instalado en Python 3.13.12, API asíncrona, diccionarios `INSERT OR REPLACE` sin CAS/versión esperada ni esquema relacional/FK de dominio, migraciones de formato interno de Beaver y dependencias transitivas extra. No se creó una segunda fuente de verdad.
- **Archivos implementados:**
  - `mason/constitution/persistence/ports.py`: puertos y comandos (`ConstitutionRepository`, `RunStore`, `PersistenceStore`, `RepositoryState`, `ProjectEvent`, `EntityBatch`).
  - `mason/constitution/persistence/sqlite.py`: implementación transaccional, CAS, aislamiento, validación de agregados/transiciones, inmutabilidad y corrupción explícita.
  - `mason/constitution/persistence/runs.py`: modelos y manifiesto canónico de run, transiciones, serialización estricta y digest.
  - `mason/constitution/persistence/errors.py`: códigos estables de error.
  - `mason/constitution/persistence/migrations/`: versión física 1, aplicación idempotente/transaccional, rechazo de versión futura y corrupción.
  - `tests/constitution/test_persistence.py`: 18 pruebas de integración/aceptación.
  - `docs/constitution/adr/0002-constitutional-persistence.md`, `docs/constitution/persistence.md`, `docs/constitution/implementation-status.md` y `AGENTS.md`.
- **Pruebas:** `PYTHONPATH=. <python3.13.12> -m unittest discover -s tests -t . -v` → 54 pruebas OK (36 previas + 18 nuevas), también con `-W error::ResourceWarning`.
- **Cobertura de aceptación:** round-trip canónico y reapertura; CAS por revisión y digest sin cambios parciales; aislamiento por `project_id`; rollback atómico ante trigger que aborta la inserción del evento; migraciones idempotentes/versión futura/corrupción; inmutabilidad, duplicados, transiciones y agregados inválidos; ciclo completo de `RunStore`, reanudación con digests coincidentes, `RUN_INPUT_MISMATCH`, `RUN_STALE_REVISION`, filtros y rechazo de secretos/campos extra; importación ligera sin libros de ML, CLI, `mason.data` ni BeaverDB.
- **Restricciones respetadas:** sin cambios en `mason/cli.py`, `pyproject.toml`, `uv.lock`, YAML ni Task API; sin dependencias nuevas. `uv lock --check` correcto.
- **Límites conservados:** persistir fuentes/spans no verifica permisos ni texto documental (CAI-03); un borrador persistido no es release ratificada; no hay autorización de actores/roles (CAI-10); integración con tracker/Task API y puente de métricas queda pospuesta y deberá consumir estos puertos.
