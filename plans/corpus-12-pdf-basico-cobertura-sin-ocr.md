# CORPUS-12 — PDF básico y cobertura sin OCR

**Estado:** implementado en el worktree `feat/corpus-pipeline` (CORPUS-12; sin commit ni push). **Fuente:** `CORPUS_PIPELINE_SPEC.md` §5–6 y lote 12. Backends alternativos, reparación CID y layout avanzado corresponden a lotes posteriores.

## Objetivo y estado comprobado

Extraer únicamente capas textuales existentes de PDF local, con cobertura y diagnóstico por página, preservando bytes, procedencia y abstención ante páginas no recuperables. `mason/data/ingestion/scanner.py` reconoce la firma `%PDF-` y clasifica `pdf`, pero no hace parseo PDF; `mason/data/config.py` no admite `pdf`, el pipeline actual solo despacha texto y ZIP habilitados, y `pyproject.toml`/`uv.lock` no declaran `pypdf`. No hay OCR ni extractor PDF implementados.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Evaluar y actualizar | `pyproject.toml`, `uv.lock` | Seleccionar y fijar `pypdf` para Python 3.13 tras verificar licencia, API, límites y lock; carga perezosa para no afectar el núcleo. |
| Crear | `mason/data/extractors/pdf.py` | Inspección, extracción textual básica por página, diagnóstico de cobertura, cifrado y corrupción; sin renderizado ni reconocimiento visual. |
| Actualizar | `mason/data/ingestion/scanner.py`, `mason/data/config.py`, `mason/data/pipelines/txt.py` | Preflight PDF, cuotas de archivo/página/recursos, formato opt-in y dispatch sin otro runner. |
| Actualizar | `mason/data/reports/manifests.py`, `mason/data/extractors/__init__.py`, `mason/data/__init__.py` | Identidad del extractor y acceso Python ligero; reutilizar snapshots, reportes y vistas existentes. |
| Crear/actualizar | `tests/data/test_pdf.py`, `docs/data/pdf.md`, `AGENTS.md` | Fixtures sintéticos, cobertura, prohibición OCR y límites observables. |

## Contrato propuesto

- **Entrada y seguridad:** exigir firma PDF, `extraction.formats` con `pdf`, `SourceRecord` exacto, tamaño y recursos acotados. PDF cifrado o con contraseña se rechaza con `DOCUMENT_ENCRYPTED`; no se intenta bypass. La compatibilidad y consumo de `pypdf` bajo entradas hostiles deben medirse antes de fijar cuotas de páginas, streams, tiempo y memoria. Si no puede garantizarse el límite dentro del proceso, usar aislamiento acotado para el parser sin crear un segundo runner público.
- **Capa textual:** usar `pypdf` como backend de referencia para texto ya presente. No llamar OCR, visión, renderizado de páginas ni modelos. Distinguir páginas con texto utilizable, vacías, con imágenes pero sin capa textual, y lectura incierta. Un PDF sin capa textual útil devuelve `PDF_NO_TEXT_LAYER` o diagnóstico más específico; no fabricar texto a partir de imágenes, trazados o metadatos.
- **Cobertura:** registrar páginas totales, extraídas, sin texto y fallidas, motivo por página y estado completo/parcial. El número de caracteres no demuestra fidelidad. Conservar número de página y localizador estable en cada bloque/procedencia; los spans deben referirse al IR exacto, nunca a offsets supuestos del PDF binario.
- **Selección:** un documento mixto con páginas materiales sin texto se rechaza por defecto; la opción existente `allow_partial_documents` solo puede aceptar una revisión `partial=True` con cobertura explícita, sujeta además a calidad y permisos. No usar una página vacía legítima como prueba automática de escaneo; clasificar con evidencia y permitir abstención.
- **Compatibilidad:** mantener digests efectivos de configuraciones no PDF, manifiestos históricos y gate de permiso/split. Añadir identidad `pdf` a manifiestos 1.1 y vistas multibloque únicamente para runs que lo usan. `mason.data` debe importar sin cargar `pypdf`, modelos o GPU.

## Pasos ordenados

1. **[x] 12.1 — Validar dependencia y límites.** Probar versión concreta de `pypdf` con Python 3.13, licencia y fixtures benignos/hostiles; fijar política de cifrado, páginas vacías, parcialidad, tamaño y tiempo antes de exponer configuración pública.
2. **[x] 12.2 — Preflight y metadatos.** Conservar hash original y validar firma, estructura, número de páginas, cifrado y cuotas sin modificar el PDF. Separar metadatos no textuales del contenido; no tratar título/autor como texto de página.
3. **[x] 12.3 — Extracción por página.** Emitir `DocumentIR` 1.1 con bloque(s) y `Provenance.page`/`Block.page`; registrar motor, versión, modo y métricas por página. Preservar texto, escritura CJK/RTL, símbolos y saltos cuando el backend los proporcione; no aplicar reparación CID ni reordenamiento geométrico todavía.
4. **[x] 12.4 — Clasificación y gate.** Construir reporte de cobertura verificable; distinguir `PDF_NO_TEXT_LAYER`, `DOCUMENT_ENCRYPTED`, `DOCUMENT_CORRUPTED`, límite y parcialidad. Enlazar con calidad, `SnapshotStore`, vistas, permisos y `verify_run` del pipeline existente.
5. **[x] 12.5 — Regresión y documentación.** Añadir fixtures sintéticos con texto digital, capa textual preexistente sobre imagen, imagen-only, mixto, vacío legítimo, cifrado, roto y sobre cuota; documentar lo que no puede inferirse con un solo backend.

## Pruebas y aceptación

- PDF digital simple produce texto por página, páginas/locators correctos, snapshot roundtrip y vistas verificadas. Una capa textual preexistente se lee sin OCR. Una imagen sin capa textual se rechaza; el mixto es parcial y se rechaza por defecto.
- PDF cifrado, truncado, de muchos objetos/páginas o con stream expansivo se detiene dentro de límites y no modifica originales. Pruebas instrumentan que no se importan ni invocan librerías/ejecutables OCR, renderizadores ni red en los caminos normales o de error.
- Páginas vacías o dudosas se diagnostican sin asumir que la salida más larga es correcta. `training_corpus` conserva el gate de permiso, split y calidad; el texto de un documento rechazado no aparece en JSONL.
- Ejecutar la suite enfocada de datos en Python 3.13, import ligero, `uv lock --check --offline`, `git diff --check` y verificadores de run. No incluir pesos, APIs remotas ni PDF ajenos sin permiso.

## Riesgos y decisiones abiertas

El umbral de cobertura material y la política exacta para páginas vacías requieren fixtures y decisión antes de fijar una API pública. `pypdf` no prueba que Unicode, orden de lectura, tablas o geometría sean fieles: el lote 12 es una baseline verificable; backends alternativos/fallback (13), CID/CMap (14–15), reparación estructural (16) y layout (17) permanecen separados. Si las cuotas del parser no pueden verificarse, limitar formatos admitidos o aislar el proceso antes de aceptar PDF no confiable.

## Evidencia de ejecución (CORPUS-12)

Implementado en `feat/corpus-pipeline` sin commit ni push, preservando los cambios previos de CORPUS-08 a 11:

- **Dependencia y lock:** `pyproject.toml` declara `pypdf>=7.1.0,<8.0.0` y `uv.lock` fija `pypdf==7.1.0` con URL/hash de wheel y sdist obtenidos de la caché offline. Se verificó `LICENSE`/METADATA: licencia BSD-3-Clause, `Requires-Python >=3.10` (clasificador 3.13), sin dependencias obligatorias en Python 3.13. La carga es perezosa y `import mason.data` no carga `pypdf`. No se añadieron extras (`crypto`, `image`, etc.); `jbig2dec_binary=None` evita ejecutables decodificadores.
- **Contrato y archivos:** `mason/data/extractors/pdf.py` (`PdfExtractor`, `preflight_pdf`, límites `apply_configuration`, bloques `pdf_page`, cobertura y diagnósticos), `mason/data/config.py` (`PdfExtractionConfig`, formato opt-in `pdf`, digest efectivo solo para configs con PDF), `mason/data/ingestion/scanner.py` (preflight PDF estricto, cifrado, corrupción, cuota de páginas y campos `InventoryRequest.max_pdf_pages`/`max_pdf_stream_bytes`), `mason/data/pipelines/txt.py` (registro, enrutado y dispatch), `mason/data/extractors/__init__.py`, `mason/data/__init__.py` y `mason/data/reports/manifests.py` (identidad `("pdf", "1.0")`). Documentación nueva en `docs/data/pdf.md` y actualizaciones en `docs/data/{pipeline-txt,ingestion,document-ir}.md` y `AGENTS.md`.
- **Política conservadora:** cada página con texto utilizable produce un bloque `pdf_page` con `Block.page`, `Provenance.page` y localizador `pdf:page[n]`; `PDF_COVERAGE` registra motor/versión/modo, totales y lista por página sin texto fuente. Página vacía sin contenido/imágenes (`PDF_PAGE_EMPTY`, INFO) no fuerza parcialidad; `image_only`, `vector_only`, `uncertain` y `failed` son materiales. Un documento con texto y páginas materiales sin texto queda `partial=True` con hoja parcial por página y `PDF_PARTIAL_EXTRACTION`; el pipeline lo rechaza por defecto (`PARTIAL_DOCUMENT`) y con `allow_partial_documents` conserva la revisión sin entrenarla. Sin ninguna página textual se devuelve `PDF_NO_TEXT_LAYER` (o `DOCUMENT_CORRUPTED` si todas fallaron); nunca se fabrica texto desde imágenes, trazados o metadatos.
- **Límites aplicados:** tamaño de archivo, `max_pages`, `max_stream_bytes` (streams declarados/decodificados Flate/LZW/RunLength/Brotli/JBIG2/arrays/imagen), `max_output_chars`, recuperación de raíz 100, xref acotado, contenedores 20k, árbol de páginas acotado, profundidad 64, XObject forms 500, 16 filtros y presupuesto de operaciones. Límites del parser se traducen a `RESOURCE_LIMIT`; cifrado a `DOCUMENT_ENCRYPTED`; estructura inválida/truncada a `DOCUMENT_CORRUPTED`. No hay timeout duro de CPU ni aislamiento en proceso separado.
- **Pruebas:** `tests/data/test_pdf.py` (10 pruebas) con fixtures PDF sintéticos propios: digital multipágina con metadatos ignorados, rotación, procedencia y vistas; capa textual sobre imagen; imagen-only/trazado/vacío/mixto/uncertain; cifrado, truncado y basura; cuotas de página/stream expansivo/salida/bytes y preflight de inventario sin modificar originales; instrumentación de importaciones OCR/render/red y procesos externos sin invocaciones; configuración/digest/OCR_FORBIDDEN; pipeline con permisos, split nulo, rechazo parcial, snapshot parcial con `allow_partial_documents`, `verify_run` y JSONL sin texto rechazado; import ligero sin `pypdf`.
- **Verificación:** Python 3.13.12 con `unittest discover -s tests/data -v` → **116 pruebas OK** (106 previas + 10 nuevas); `uv lock --check --offline` OK; `git diff --check` OK. No se ejecutó la suite Constitution, OCR, renderizado, red, modelos ni PDFs externos.
- **Límites/decisiones pendientes:** sin backends alternativos/fallback (13), CID/CMap/ToUnicode/fuentes (14–15), reparación estructural (16) ni layout/geometría/tablas (17). La política de materialidad y páginas vacías se fijó de forma conservadora y binaria; queda pendiente calibrar el umbral con un corpus autorizado más amplio y revisar si se requiere aislamiento de proceso/timeout duro para PDFs no confiables a escala. `pypdf` no demuestra fidelidad Unicode/orden de lectura; la cobertura no mide corrección semántica.
