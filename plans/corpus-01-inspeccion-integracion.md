# CORPUS-01 — Inspección e integración

**Estado:** ejecutado (27 de diciembre de 2026)

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §0, §2, §13–14 y §18, lote 01; `AGENTS.md`.

**Dependencia:** checkout de Mason y contratos constitucionales existentes.

**Resultado esperado:** mapa verificado de interfaces reales, propuestas y diferidas, con baseline reproducible y fronteras que permitan construir `mason.data` sin duplicar contratos ni alterar la CLI.

## Objetivo

Actualizar el reconocimiento original del spec a la arquitectura actual. Registrar que `mason.contracts`, el puente de fuentes constitucionales, SQLite y la suite `unittest` ya existen; separar esas capacidades del pipeline documental, Task API, YAML compartido y tracker, que siguen pendientes.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Crear | `docs/data/integration-map.md` | Inventario comprobado, tabla de fronteras, hashes, persistencia, empaquetado y baseline. |
| Leer | `mason/contracts/`, `mason/constitution/sources/`, `mason/constitution/persistence/` | Reutilizar identidades, permisos, revisiones y spans existentes. |
| Leer | `pyproject.toml`, `uv.lock`, `mason/cli.py`, `tests/` | Verificar runtime, dependencias, comandos y pruebas reales. |

No crear todavía `mason.data`, otra CLI, otro tracker ni persistencia paralela. La decisión de SQLite de `docs/constitution/adr/0002-constitutional-persistence.md` gobierna el almacén constitucional, no define por sí sola un almacén de texto de corpus.

## Pasos de ejecución

1. **01.1 — Inventario real.** Registrar rama, commit, Python 3.13, dependencias, CLI, contratos, pruebas y estado concurrente del árbol. Marcar cada API del spec como existente, propuesta o diferida.
2. **01.2 — Fronteras compartidas.** Documentar propiedad de Data Curation, `mason.contracts` y Constitution. Mapear `SourceRecord`, `DocumentRevision`, `EvidenceSpan`, finalidad, hashes, IDs, hojas y offsets Unicode al futuro DocumentIR y `DocumentReader`.
3. **01.3 — Persistencia y distribución.** Precisar que los snapshots textuales futuros tendrán digest y retención propios; no crear una segunda fuente de verdad de metadatos ni inferir capacidades de BeaverDB, YAML o Task API. Registrar impacto de dependencias, extras y licencias.
4. **01.4 — Baseline.** Ejecutar importaciones ligeras, pruebas enfocadas de contratos/fuentes y ayudas de CLI con Python 3.13; documentar fallos y límites observados sin ejecutar modelos ni descargas.

## Estrategia de pruebas y aceptación

- El mapa distingue código actual, propuesta y decisiones pendientes; no presenta el README como API disponible.
- Los contratos comparten identidad de fuente/revisión; un span usa índices de puntos de código Unicode sobre texto exacto de hoja y no se reancla al cambiar la revisión.
- Calidad de extracción, permisos por finalidad, autorización remota y autoridad normativa permanecen separados.
- El baseline identifica comandos y resultados reproducibles; `chat`, `merge` y `export` no se ejecutan con pesos reales.

## Riesgos y decisiones abiertas

- El lector `utf8` constitucional usa el hash del texto íntegro. Un digest multibloque nuevo no puede reinterpretar esas revisiones históricas.
- La fórmula de revisión documental, el propietario físico del snapshot, la revocación/retención y la sincronización de registros requieren contratos posteriores.
- PyYAML no es dependencia directa, Unsloth sí lo es pese al README; modificar empaquetado global es una decisión transversal.

## Criterio de terminado

Lote aceptado cuando el mapa describe interfaces reales/futuras, estado de BeaverDB, propuesta de paquete y baseline de regresión sin alterar operaciones de modelos.

## Evidencia de ejecución

- `docs/data/integration-map.md` contiene inventario, frontera de propiedad, tabla de campos, mapeo al lector, límites de persistencia y baseline.
- Python 3.13.12; importación de contratos y fuentes sin cargar `torch`/`transformers`; 21 pruebas enfocadas de contratos y fuentes OK; cinco ayudas de CLI correctas por `python -m mason.cli`.
- `.venv/bin/mason` no estaba instalado como ejecutable de consola; no se probó la conversión real de modelos ni la suite completa durante el trabajo constitucional concurrente.
