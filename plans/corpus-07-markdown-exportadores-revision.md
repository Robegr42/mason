# CORPUS-07 — Markdown y exportadores de revisión

**Estado:** implementado en el worktree `feat/corpus-pipeline` (CORPUS-07; sin commit).

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §3–4, §8, §12–14 y §18 (lote 07); `docs/data/document-ir.md`, `docs/data/pipeline-txt.md`, `docs/data/normalization-quality.md`.

**Dependencia:** CORPUS-02 a CORPUS-06 en el worktree `feat/corpus-pipeline`. Preservar sus cambios sin commit y la interpretación exacta de revisiones, digests, permisos y spans.

**Resultado esperado:** entrada Markdown local estructurada en `DocumentIR` 1.1 y vistas TXT/Markdown deterministas obtenidas del mismo snapshot, sin reextraer el original ni duplicar texto de padres e hijos.

## Objetivo y estado inicial al planificar

`mason.data` ya contiene `Block` con hijos ordenados, procedencia, atributos y digest de hojas; `ExtractorRegistry` registra extractores explícitos y `SnapshotStore` publica revisiones inmutables por proyecto. El inventario clasifica un archivo Markdown UTF-8 como `text`, sin distinguirlo de TXT; `PlaintextExtractor` lo convertiría en una sola hoja `text`. `mason/data/pipelines/txt.py` solo procesa TXT y `document_plain_text()` exige exactamente una hoja. No hay parser Markdown, exportador de revisión multibloque, CLI de datos ni Task API. `markdown-it-py` figura en `uv.lock` como transitiva, pero no es dependencia directa ni contrato aprobado.

La frase inicial de `docs/data/document-ir.md` aún dice que no existen snapshots ni vistas; la documentación del lote 05 demuestra lo contrario. Corregir esa descripción al documentar este lote, sin alterar el contrato histórico de DocumentIR.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/extractors/markdown.py` | Parseo local y acotado, AST a bloques IR, diagnósticos, localizadores y revisión determinista. |
| Crear | `mason/data/exporters/document.py` | Serializadores por documento a TXT y Markdown desde `Document`, con recorrido único de hojas. No reemplazan el JSONL de entrenamiento. |
| Actualizar | `mason/data/registry.py`, `mason/data/ingestion/scanner.py`, servicio de `mason/data/pipelines/` | Enrutamiento explícito de `.md`/`.markdown` después de preflight textual; reutilizar almacenamiento, reportes y permisos sin duplicar runner. |
| Actualizar si se decide | `pyproject.toml`, `uv.lock` | Declarar directamente el parser AST elegido; su presencia transitiva no basta. Evaluar compatibilidad Python 3.13, licencia y coste antes del cambio. |
| Actualizar | `mason/data/__init__.py`, `docs/data/document-ir.md`, `docs/data/pipeline-txt.md`, `AGENTS.md` | API real y estado, compatibilidad, límites y diferencia entre snapshot y vista. |
| Crear | `tests/data/test_markdown.py`, `tests/data/test_document_export.py`, `docs/data/markdown.md` | Fixtures sintéticos, roundtrip de snapshots, vistas y seguridad del parser. |

Los módulos son orientativos: ampliar los existentes cuando baste. No crear otra CLI raíz ni duplicar `SourceRecord`, `DocumentRevision`, `SnapshotStore` o el sistema de manifiestos.

## Contrato que se fija al implementar

- **Formato y ruta.** El inventario mantiene su admisibilidad `text`; la extensión permitida y la configuración explícita seleccionan Markdown, nunca una inferencia de permiso. Verificar bytes, límites, raíz y hash antes del parser. No tratar un `.md` como TXT por accidente cuando se solicita Markdown. Documentar si se añade un discriminador de formato sin reinterpretar manifiestos TXT 1.0.
- **Parser.** Elegir un parser AST Markdown con versión fijada y soporte comprobado de bloques, fences, enlaces y tablas antes de codificar el adaptador. Definir explícitamente el perfil de tablas y frontmatter. El parser no descarga recursos, no ejecuta HTML, código ni URLs y no concede autoridad. El frontmatter, si se admite, es dato no confiable: tamaño acotado, parser seguro y metadatos permitidos; no sobrescribe identidades, permisos ni configuración.
- **IR.** Representar encabezados, párrafos, listas/ítems, citas, tablas/filas/celdas, código, links y texto `unknown` con vocabulario y atributos versionados. Un padre tiene hijos o texto, nunca ambos. Cada hoja lleva texto exacto y procedencia con localizador estable; para sintaxis sin correspondencia textual inequívoca, conservar contenido disponible y marcar parcialidad o diagnóstico. IDs estables respecto del mismo archivo/configuración, sin depender de orden aleatorio.
- **Revisión y evidencia.** Mantener `source_sha256` de bytes, `derived_sha256` `mason-leaves-1` de hojas ordenadas y `snapshot_sha256` del IR. Estructura, orden, texto o configuración distintos producen revisión nueva; los spans de una revisión anterior no se reanclan. La vista serializada no reemplaza el texto exacto de hojas para evidencia.
- **Vistas.** TXT y Markdown se generan desde el mismo `Document` y no leen `Source.content`. El recorrido de árbol visita cada hoja una vez y usa separadores tipados/versionados; no promete recuperar los bytes originales de Markdown. Fences, indentación, tablas, listas y encabezados deben quedar legibles sin perder contenido. Identificar formato, versión, revisión y digest de la vista; distinguirlo del hash del snapshot. La exportación no concede permiso de entrenamiento y respeta acceso/retención al recuperar snapshots.
- **Compatibilidad.** `document_plain_text()` sigue siendo la vista estricta de TXT de una hoja. Si se incorpora Markdown al flujo de corpus, usar un serializador multibloque explícito y verificar su `text` contra el mismo snapshot en `verify_run`; versionar cualquier cambio de schema/manifiesto y mantener legibles runs previos. No forzar Markdown a la ruta TXT actual sin esta verificación.

## Pasos de ejecución

1. **07.1 — Cerrar vocabulario y parser.** [x] `markdown-it-py` 4.0.0 (MIT, Python >=3.10), perfil `commonmark-gfm-tables-1.0`; HTML literal con diagnóstico, frontmatter YAML seguro acotado, tabla AST→IR y localizadores `md:<ruta>` documentados en `docs/data/markdown.md`.
2. **07.2 — Preflight y enrutamiento.** [x] `InventoryEntry.format` sigue siendo `text`; `extraction.formats` explícito enruta `.md`/`.markdown`, sin tratar Markdown como TXT por accidente; bytes, hash, raíz, UTF-8 estricto, controles y cambios de archivo se comprueban antes del parser.
3. **07.3 — Extractor Markdown.** [x] `MarkdownExtractor` en `mason/data/extractors/markdown.py` construye `ExtractionResult`/`DocumentIR` 1.1 con orden, árbol sin duplicación padre/hijo, diagnósticos, cuotas y hashes deterministas; código/tabla se conservan y no hay fetch ni ejecución.
4. **07.4 — Serializadores por revisión.** [x] `DocumentView`, `render_document_txt`, `render_document_markdown` y `verify_document_view` en `mason/data/exporters/document.py`; recorrido único de hojas, reglas versionadas y prueba desde snapshot sin fuente original.
5. **07.5 — Integración acotada.** [x] El pipeline enruta Markdown, reutiliza registro/calidad/snapshots/reportes, exporta registros JSONL 1.2 con `text_view` y verifica el serializador contra el snapshot; conserva runs TXT 1.0/1.1 y exige `training=allowed` y split explícito (`null` no es train).
6. **07.6 — Documentar y verificar.** [x] `docs/data/markdown.md`, actualizaciones en `docs/data/document-ir.md`, `docs/data/pipeline-txt.md` y `AGENTS.md`; pruebas `tests/data/test_markdown.py` y `tests/data/test_document_export.py`.

## Estrategia de pruebas y aceptación

- Fixture con heading, lista anidada, cita, tabla, link, fence con lenguaje e indentación, texto RTL/CJK/emoji y frontmatter opcional. Orden y texto de código sobreviven; ninguna hoja se cuenta dos veces en TXT ni Markdown.
- El mismo snapshot genera ambas vistas con bytes reproducibles para una misma versión de reglas. Una revisión adulterada falla al leer; un span de la revisión padre no se resuelve contra la nueva. Las vistas se etiquetan como derivadas, nunca como fuente de evidencia exacta.
- URL remota, imagen, HTML embebido, frontmatter hostil, Markdown enorme y sintaxis rota no ejecutan red/código, no alteran permisos y producen estado o diagnóstico trazable.
- Regresión del recorrido TXT, JSONL, `split=null`, aislamiento por proyecto y gates de calidad/permisos. Ejecutar `unittest discover -s tests/data` con Python 3.13 y PyYAML, importación ligera, `uv lock --check --offline` si cambia dependencia y `git diff --check`; sin suite Constitution, descargas, OCR ni modelos.

## Riesgos y decisiones abiertas

- Seleccionar parser y perfil de Markdown (CommonMark frente a extensiones de tablas), política de HTML embebido y frontmatter. No depender de `markdown-it-py` solo por su presencia transitiva en el lock.
- Fijar cómo mapear links, imágenes y sintaxis no textual al IR: texto visible, destino sanitizado y diagnóstico; nunca extraer o cargar recursos remotos por implicación.
- Decidir si la vista de entrenamiento multibloque entra en este lote o se limita a exportación por documento. Si entra, versionar serializador y verificador; no reutilizar `document_plain_text()` como si aceptara múltiples hojas.
- El snapshot de Markdown puede ser mayor que el texto; definir cuotas para AST, profundidad, nodos y salida además del límite de bytes de entrada. No afirmar aislamiento de parser no implementado.

## Criterio de terminado

CORPUS-07 termina cuando un Markdown local produce un `DocumentIR` revisionado y verificable con bloques ordenados y diagnósticos, y el mismo snapshot puede exportarse a TXT y Markdown sin duplicar ni reextraer texto. La ruta TXT previa, los permisos, los hashes y los spans conservan su significado.

## Evidencia de ejecución

Implementado en `feat/corpus-pipeline` sin commit:

- Parser/dependencia: `markdown-it-py` 4.0.0 como dependencia directa en `pyproject.toml`/`uv.lock` (perfil `commonmark-gfm-tables-1.0`, tablas GFM, frontmatter `yaml`/`none`, HTML literal con diagnóstico). Import perezoso; `import mason.data` no carga parser, PyYAML, modelos ni CLI.
- Código: `mason/data/extractors/markdown.py`, `mason/data/exporters/document.py`, cambios en `mason/data/__init__.py`, `mason/data/config.py`, `mason/data/ingestion/scanner.py` (dispatch con formato opcional), `mason/data/pipelines/txt.py`, `mason/data/extractors/__init__.py`, `mason/data/exporters/__init__.py`, `mason/data/exporters/jsonl.py`, `mason/data/reports/manifests.py` y `mason/data/reports/run_report.py`.
- Contrato: IR 1.1 con vocabulario versionado; TXT/Markdown views `DocumentView` v1; `document_plain_text()` sigue estricto para una hoja; pipeline TXT histórico sin cambios de esquema/digest; modo Markdown/multibloque con manifiestos/reportes 1.1, registros 1.2 y verificación `text`+`text_view` contra snapshot.
- Pruebas: `tests/data/test_markdown.py` (7) y `tests/data/test_document_export.py` (5). Comando ejecutado con Python 3.13 y caché de PyYAML/markdown-it-py:
  `python3.13 -m unittest discover -s tests/data` → **71 pruebas OK** (59 previas + 12 nuevas).
- Otras comprobaciones: `uv lock --check --offline` OK; import ligero sin `torch`/`transformers`/`markdown_it`/`yaml`; `git diff --check` sin errores. No se ejecutó suite Constitution, OCR, modelos, red ni descargas de pesos.
- Límites/decisiones: HTML/XHTML/EPUB y fórmulas quedan para lotes posteriores o como texto literal; énfasis inline se aplana; frontmatter se conserva como bloque (no hay campo de metadata raíz en Document 1.1); tablas sin encabezado se serializan como líneas de texto en Markdown; sin CLI de datos, Task API, tracker ni autenticación multiusuario.
