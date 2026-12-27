# Mapa de integración de corpus: inventario 01.1

Corte: 27 de diciembre de 2026, rama `main`, HEAD `77bcbc0`, con cambios constitucionales concurrentes sin confirmar. Es una fotografía del checkout, no una aprobación de interfaces futuras. Fuentes: `CORPUS_PIPELINE_SPEC.md`, `pyproject.toml`, `mason/`, `tests/` y ADR constitucional 0002. El estado sucio puede evolucionar independientemente del commit citado.

## Capacidades e integración

| Área / API de la especificación | Estado comprobado | Integración o límite |
| --- | --- | --- |
| Paquete `mason.data`, servicios `prepare`, `create_view`, exportación y reanudación | Propuestos; no existe el paquete | La estructura y servicios del spec §§2, 13 son diseño, no API disponible. |
| `DocumentIR`, bloques, diagnósticos, snapshots y registro de extractores | Propuestos | Sin implementación de IR ni adaptador de lectura real; no confundir el bloque provisional constitucional con el IR del spec. |
| Ingestión multiformato, PDF sin OCR, normalización, calidad, deduplicación, splits y JSONL de corpus | Propuestos | Tampoco existen las vistas y manifiestos de corpus especificados; extracción, permisos y autoridad son decisiones separadas. |
| `SourceRecord`, `SourcePermission`, `DocumentRevision`, `EvidenceSpan` y enums | Existentes en `mason.contracts` | Contratos neutrales de biblioteca estándar; JSON canónico y hashes en `mason/contracts/canonical.py`. No son un DocumentIR completo. |
| `DocumentReader`, `CuratedDocument`, `Block`, `ingest_text`, `inventory`, `verify_span`, `commit_span` | Existentes en `mason.constitution.sources` | Puente provisional; ingesta UTF-8 de TXT/Markdown como texto, con permiso constitucional explícito y hash verificado. El lector es una frontera de confianza, no un extractor general. La verificación de spans comprueba revisión, permisos, bloque y extracto; el caso UTF-8 tiene comprobación adicional del hash de texto completo. |
| `ConstitutionRepository`, `RunStore`, `PersistenceStore`, `SQLiteStore` | Existentes en `mason.constitution.persistence` | SQLite local, CAS, aislamiento por proyecto y migraciones; ADR `docs/constitution/adr/0002-constitutional-persistence.md`. No establece almacenamiento de snapshots de corpus. BeaverDB figura como dependencia pero fue descartado para persistencia constitucional. |
| CLI `mason` | Existente | `mason.cli:app` registra `chat`, `merge`, `export` y `constitution`; exportar el modelo está sin implementar. La CLI de Constitution tiene revisión y otros comandos locales; no existe comando de corpus ni `mason run`. |
| YAML común, Task API, tracker y adaptadores de datos | Diferidos | README y spec los describen como dirección o integración futura; no son capacidades actuales. No crear otro runner ni tracker por inferencia. |
| Extracción por modelos, OCR o recuperación por visión | Fuera de alcance / prohibido para curaduría | La propuesta no permite OCR ni reconstrucción generativa de caracteres; calidad textual no concede permisos ni autoridad. |

La afirmación del spec §0.1 de que faltan harness constitucional, contratos y pruebas está desactualizada. La propuesta de almacenamiento y APIs del spec no sustituye la ADR ni evidencia que exista un tracker. `mason/constitution/sources/bridge.py` conserva un hash especial para el texto UTF-8: una futura integración no debe reinterpretar revisiones ni reanclar evidencia silenciosamente.

## Empaquetado y pruebas

`pyproject.toml` declara Python >=3.13, Hatchling y las dependencias directas `beaver-db`, `lingo-ai`, `llama-cpp-python`, `peft`, `rich`, `transformers`, `typer` y `unsloth`; `uv.lock` acompaña la configuración. Los extras de datos y PyYAML directo no están declarados. Que el núcleo contractual sea ligero no implica una instalación global ligera; el README presenta Unsloth como opcional aunque aquí es dependencia directa. Cambios globales de dependencias requieren decisión separada.

Las pruebas existentes usan `unittest`, con fixtures y pruebas constitucionales bajo `tests/`; el árbol observado contiene 51 archivos `test*.py`, incluidos archivos aún no rastreados de trabajo concurrente. No se atribuye al conteo una suite estable ni se ejecuta aquí el gate de 01.4.

## Baseline reproducible de inventario

En la raíz del repositorio, sin red ni descargas:

```bash
.venv/bin/python --version
.venv/bin/python -c 'import importlib.util; print("typer:", bool(importlib.util.find_spec("typer"))); print("mason.data:", bool(importlib.util.find_spec("mason.data")))'
git branch --show-current
git rev-parse --short HEAD
git status --short
rg --files tests -g 'test*.py' | wc -l
```

En este corte: Python **3.13.12**, `typer: True`, `mason.data: False`, rama `main`, HEAD `77bcbc0`, 51 archivos de prueba. `python3.13` no estaba en PATH; `uv python find 3.13` identificó `.venv/bin/python3`. El estado inicial tenía 36 entradas modificadas o no rastreadas, principalmente de Constitution; estos números son una instantánea, no una condición de limpieza. Inspeccionar `git status --short` nuevamente antes de cualquier cambio. No se han ejecutado aquí CLI, importación ligera de regresión ni pruebas enfocadas: su ejecución y criterio de regresión corresponden a 01.4.

## Pendientes identificados en 01.1 (resueltos o precisados abajo)

La tarea 01.2 debe contrastar campos e invariantes de identidad, revisión y evidencia con el futuro DocumentIR y `DocumentReader`. La 01.3 debe resolver propiedad y retención de snapshots, límites de persistencia, configuración y empaquetado. Siguen abiertas la representación y hash del texto multibloque, política de IDs/revisiones y eventual dependencia YAML. Estas cuestiones no quedaban decididas por el inventario 01.1; las secciones siguientes registran decisiones y pendientes. No se ha iniciado implementación de datos ni de lotes posteriores.

## Lote 01.2 — Fronteras y compatibilidad (27-12-2026)

**Decisión de arquitectura para implementación futura:** Data Curation es dueño de extracción, bloques, diagnósticos, procedencia de transformación, snapshots textuales y resolución exacta; `mason.contracts` define los registros neutrales compartidos; Constitution conserva la selección de fuentes, evidencia, autoridad, decisiones y ratificación. Se comparte la identidad existente, no se crea otra identidad constitucional. Los metadatos comunes se registran como `SourceRecord`/`DocumentRevision`, no como un segundo registro independiente. Los campos del IR que los reflejen son referencias o proyecciones comprobadas, no otra fuente de verdad. El registro constitucional actual es propietario de su copia local y sus eventos CAS; la sincronización entre un futuro registro de datos y cada proyecto constitucional todavía requiere un contrato explícito. Ningún parser otorga permisos ni autoridad.

| Frontera / campos | Invariante para el futuro adaptador |
| --- | --- |
| `SourceRecord`: `project_id`, `source_id`, `source_revision`, `document_id`, `source_sha256` | Identidad única compartida por proyecto; hash de bytes originales. `document_id` puede ser nulo en el contrato, pero se requiere para registrar una revisión documental. No colapsar identidades de fuentes duplicadas. |
| Fuente: tipo, título, autor, fecha, URI sanitizada, idioma, licencia, estado, diagnósticos y `permissions` | Preservar valores conocidos y nulos. `SourcePermission` separa finalidad, estado y autorización remota; no inferir permiso ni autoridad. Constitución comprueba estado y permiso `constitutional_sources`; cambios de permisos en revisiones de una fuente bloquean conservadoramente la verificación actual. |
| `DocumentRevision`: `document_id`, `revision_id`, `source_id`, `source_revision`, hashes | Coincidir con la fuente y el span; `derived_sha256` opcional en fuente debe coincidir si está presente. Nunca recalcular revisiones existentes con otra regla. |
| Revisión: `extractor_name`, `extractor_version`, `ir_schema_version`, `config_sha256`, `run_id`, `parent_revision_id`, `storage_ref` | Preservar versiones y procedencia; padre distinto de sí mismo. Cambio de bytes, texto, segmentación, orden, extractor o configuración genera nueva revisión identificable; registrar linaje. Un cambio de permisos se registra independientemente y no reescribe evidencia histórica. La fórmula general de IDs y cuándo un cambio sin efecto textual requiere nueva revisión quedan para contrato compartido. |
| IR futuro: bloques ordenados, `block_id`, texto, hijos, localizadores, cobertura y diagnósticos | IDs únicos dentro de revisión; hojas con texto exacto, orden estable, sin duplicar texto padre/hijo. Texto inaccesible, parcial o ausente no se sustituye por aproximación. |
| `EvidenceSpan`: identidades anteriores, `derived_sha256`, `block_id`, `offset_start/end`, `excerpt_sha256`, excerpt opcional, cobertura y localizadores | Offset base cero, fin exclusivo, puntos de código Unicode del texto exacto de hoja; `0 <= start < end <= len(text)`. SHA-256 del UTF-8 exacto del fragmento; página, sección y localizador, si se dan, deben coincidir; página comienza en 1. `FULL_BLOCK` cubre la hoja completa. Sin normalización posterior ni búsqueda aproximada. |

**Hashes y discrepancia del spec §4:** `source_sha256` identifica bytes originales; `excerpt_sha256` identifica UTF-8 exacto del fragmento. El puente `utf8` vigente calcula `derived_sha256` sobre el UTF-8 exacto del texto completo y además lo compara con `source_sha256`; no hay cálculo común implementado para documentos multibloque. La propuesta del spec de usar el hash del IR completo para `derived_sha256` no puede aplicarse retroactivamente. Para nuevos documentos multibloque se propone una representación versionada de hojas ordenadas con IDs y texto exacto, serializada con JSON canónico existente y sin normalización implícita; su digest textual y el digest del snapshot completo serían distintos. La estructura exacta, tratamiento de hojas sin texto y compatibilidad de ese digest con todos los consumidores requieren acuerdo explícito y fixtures antes de fijar el contrato; no se presenta como API o algoritmo implementado. El snapshot debe tener digest propio, sin campos volátiles, y no cambiar el significado de hashes históricos.

**Mapeo futuro a `DocumentReader`:** su único método actual es `get_document(project_id, document_id, revision_id) -> CuratedDocument | None`. Un adaptador de datos recuperaría el snapshot exacto por esas identidades, verificaría integridad, identidad, versión, acceso y correspondencia de digest antes de devolver la revisión y el árbol `Block` con IDs, texto, hijos, página, sección, locator y parcialidad fieles. `verify_span` cruza fuente y revisión registradas, exige permisos y documento completo, busca hojas y valida offsets y extracto. Para formatos distintos de `utf8`, hoy confía en el lector respecto al digest global; esa confianza obliga al adaptador futuro y no equivale a comprobación existente. La indisponibilidad o denegación debe fallar sin resolver contra otra revisión; el mapeo concreto de errores y política de retención queda por acordar. La API más amplia del spec es propuesta, no protocolo implementado.

## Lote 01.3 — Persistencia, configuración y distribución

La ADR 0002 gobierna SQLite constitucional: metadatos, eventos y CAS locales, no almacén de texto de corpus. Se propone que Data Curation posea snapshots inmutables y protegidos, direccionables mediante una referencia y digest verificados; el registro común posee identidad, metadatos y permisos, y Constitution guarda sus registros de proyecto y referencias, no una segunda copia autoritativa de texto. Originales, snapshots y permisos deben tener control de acceso y retención explícitos; conservar revisiones mientras política y permisos lo permitan, y fallar cerrado si se han retirado. Backend, transacciones entre almacenes, política de borrado/revocación, ciclo de vida e interoperabilidad de registros quedan abiertos. No se presupone que SQLite constitucional sea el backend del corpus ni se introduce tracker. BeaverDB fue descartado para Constitution aunque sigue declarado como dependencia global.

El núcleo futuro debe poder importarse sin Torch, Transformers, runtimes ML, red ni extras; esto no significa que la instalación actual de `mason-ai` sea ligera. Python >=3.13, Hatchling y Typer son reales. La Task API, configuración YAML compartida y tracker son futuros: integrar cuando exista contrato común, sin inventar interfaces. Para lote 05, decidir si PyYAML debe ser dependencia directa o si se usa configuración común; solo un parser seguro sin tags arbitrarios. No agregar dependencias ahora. El proyecto tiene licencia MIT; licencias de dependencias y modelos son independientes. Los extras propuestos `pdf`, `pdf-repair`, `office`, `ebooks`, `web`, `language`, `dedup`, `parquet`, `legacy` no existen: revisar versiones, transitivas, compatibilidad 3.13 y licencias antes de introducir cada uno. La especificación señala PyMuPDF AGPL/comercial y modelos fastText con condiciones propias; no asumir que un extra resuelve obligaciones legales. No habilitar OCR ni instalar sus dependencias para recuperación. Reorganizar Unsloth y demás dependencias globales requiere decisión transversal separada.

## Lote 01.4 — Baseline ejecutado

Corte 27-12-2026, HEAD `77bcbc0`, checkout con trabajo constitucional concurrente. Desde la raíz, sin descargas ni ejecución de modelos:

```bash
.venv/bin/python --version
.venv/bin/python -c 'import sys; import mason.contracts, mason.constitution.sources; print("torch cargado:", "torch" in sys.modules); print("transformers cargado:", "transformers" in sys.modules)'
.venv/bin/python -m unittest tests.contracts.test_contracts tests.constitution.test_sources
.venv/bin/python -m mason.cli --help
.venv/bin/python -m mason.cli chat --help
.venv/bin/python -m mason.cli merge --help
.venv/bin/python -m mason.cli export --help
.venv/bin/python -m mason.cli constitution --help
```

Resultado: Python 3.13.12; importaciones correctas sin cargar `torch` ni `transformers`; **21 pruebas OK**; cinco ayudas correctas con `chat`, `merge`, `export` y `constitution` registrados. `.venv/bin/mason --help` falló porque no existe ese ejecutable en este entorno; se verificó el punto de entrada equivalente mediante módulo, sin afirmar instalación de consola. La CLI importa módulos de chat y merge; la prueba de importación ligera solo cubre contratos y fuentes, no la CLI ni una instalación sin dependencias. No existe todavía `mason.data` para medir su importabilidad. No se ejercitaron inferencia ni fusión con pesos, ni exportación real: el código de exportación contiene `raise NotImplemented` y no proporciona conversión funcional. No se ejecutó la suite completa por el trabajo concurrente; no se atribuyen fallos adicionales sin comprobar.

**Gate de regresión para el lote 02:** repetir las 21 pruebas y cinco ayudas, verificar que el núcleo de datos nuevo y los contratos/fuentes se importen sin cargar runtimes ML ni usar red, y añadir pruebas de contratos nuevos y spans Unicode. Investigar diferencias contra este corte sin atribuir automáticamente al lote 02 cambios constitucionales concurrentes. Este documento fija una propuesta técnica revisable; la aprobación del mapa y los contratos compartidos corresponde al mantenedor, no se presume.
