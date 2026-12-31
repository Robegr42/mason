# PDF básico y cobertura por página (CORPUS-12)

CORPUS-12 añade extracción local de **capa textual preexistente** en PDF con `pypdf` como backend de referencia. El alcance básico inspecciona páginas, extrae texto con el modo `plain`, registra cobertura por página, diagnostica abstención y exige `allow_partial_documents` para conservar revisiones mixtas parciales. CORPUS-13 añade fallback textual opt-in, documentado en [pdf-fallback.md](pdf-fallback.md). Sin activarlo, este contrato y sus revisiones permanecen iguales. CORPUS-14 añade diagnóstico opt-in de caracteres, documentado en [pdf-characters.md](pdf-characters.md). CORPUS-15 añade recuperación determinista opt-in, documentada en [pdf-recovery.md](pdf-recovery.md), que reutiliza ese diagnóstico y se abstiene ante evidencia insuficiente. CORPUS-16 añade reparación estructural opt-in sobre copia temporal, documentada en [pdf-repair.md](pdf-repair.md), con recibo y linaje en revisión y procedencia. CORPUS-17 añade orden geométrico opt-in en [pdf-layout.md](pdf-layout.md) y CORPUS-18 añade estructura y ruido local opt-in en [pdf-structure.md](pdf-structure.md). No hay OCR, visión, renderizado de páginas, modelos, red ni descifrado. El layout sigue fuera del modo básico de CORPUS-12.

## Dependencia y carga ligera

- `pyproject.toml` declara `pypdf>=7.1.0,<8.0.0`; `uv.lock` fija `pypdf==7.1.0` (licencia **BSD-3-Clause**, `Requires-Python >=3.10`, sin dependencias obligatorias en Python 3.13). Se verificó con Python 3.13.12 y fixtures sintéticos propios.
- `mason.data` y `mason.data.extractors.pdf` **no importan `pypdf` al cargarse**. La importación ocurre dentro de `preflight_pdf` / `PdfExtractor.extract`; `PdfExtractor.available()` solo consulta `importlib.util.find_spec`. Sin `pypdf`, el registro devuelve `DEPENDENCY_MISSING`.
- No se usan extras de `pypdf` (`crypto`, `image`, `full`, etc.), no se habilitan proveedores de cifrado y se configura `jbig2dec_binary=None` para impedir la invocación de un decodificador externo. El texto se extrae con `extraction_mode="plain"`; no se llama a `images`, renderizado, OCR ni a la red.

## Selección y configuración

PDF es opt-in mediante `data_curation.extraction.formats` con `"pdf"`. La API Python equivalente añade `PdfExtractionConfig`:

```yaml
data_curation:
  extraction:
    formats: ["pdf"]
    allow_partial_documents: false   # true conserva revisión parcial, nunca la entrena
    pdf:
      max_pages: 1000                # cuota de páginas
      max_stream_bytes: 16777216     # 16 MiB por stream decodificado
      max_output_chars: 16777216     # 16 MiB de texto extraído
      # CORPUS-14: opt-in independiente; ver pdf-characters.md
      character_diagnostics: false
      # CORPUS-15: requiere character_diagnostics; ver pdf-recovery.md
      character_recovery: false
      # CORPUS-16: reparación estructural opt-in; ver pdf-repair.md
      repair: false
```

- Los tres límites son enteros positivos. `pdf` solo puede declararse si `"pdf"` está en `formats`; declarar opciones con el formato inactivo produce `CONFIG_INVALID`.
- Las claves `pdf` solo aparecen en `effective_dict()` y cambian el `effective_sha256` cuando el formato está activo. Las configuraciones históricas sin PDF conservan su digest, manifiestos y recorrido TXT/Markdown.
- El pipeline registra `PdfExtractor` en el registro existente, enruta `.pdf` solo con `formats` explícito, y usa el extractor `pdf` (o `mixed` en selecciones múltiples) en manifiestos y reportes documentales 1.1. No hay segundo runner.
- Cualquier clave o valor con tokens OCR/visión sigue rechazándose como `OCR_FORBIDDEN` antes de inventariar o extraer; no existe modo OCR de PDF.
- `repair: true` permite que el inventario clasifique un `DOCUMENT_CORRUPTED` elegible como `repair_pending` sin ejecutar reparación allí. El pipeline valida el `SourceRecord` y aplica un único intento acotado sobre una copia temporal; los bytes reparados son explícitos, conservan la identidad original y registran `PDF_STRUCTURAL_REPAIR` y linaje `source_repair`. Ver [pdf-repair.md](pdf-repair.md).

## Frontera de ingesta y preflight

El inventario reconoce `.pdf` por extensión y firma `%PDF-`; una extensión incompatible se rechaza con `FORMAT_MISMATCH`. Antes de admitir un PDF, el scanner ejecuta `preflight_pdf` con los mismos límites de página y stream del extractor (`InventoryRequest.max_pdf_pages` / `max_pdf_stream_bytes`, poblados por el pipeline desde `extraction.pdf`):

- Abre el stream con `PdfReader(..., strict=True)` y límites acotados de `pypdf` (recuperación de raíz, índice xref, árbol de páginas, contenedores, decodificación).
- Rechaza PDF cifrado o con contraseña con `DOCUMENT_ENCRYPTED`; no intenta descifrar ni aplicar bypass.
- Rechaza estructura inválida, truncada o con marcador EOF ausente con `DOCUMENT_CORRUPTED`.
- Rechaza más de `max_pdf_pages` páginas con `RESOURCE_LIMIT`.
- No modifica el original ni extrae texto; conserva el hash SHA-256 calculado por el inventario. El preflight no sustituye la validación de permisos, hash, `SourceRecord` y cuota de bytes (`max_file_bytes` del inventario y `extraction.max_bytes` del extractor).
- Los límites de streams decodificados y salida se aplican durante la extracción real, donde se descomprimen contenido y se detectan streams expansivos. Un PDF que pasa el preflight pero excede esos límites termina en `RESOURCE_LIMIT`.

El pipeline sigue comprobando `SourceRecord` exacto, proyecto, estado aceptado, digest del inventario, `document_id`, `formats` habilitado y formato de inventario esperado antes de entregar bytes al extractor.

## Extracción, IR y procedencia

Cada página con texto utilizable produce un bloque `BlockIR` 1.1 `kind="pdf_page"`:

- Localizador estable `pdf:page[n]` (1-based) y `Block.page`/`Provenance.page` = `n`.
- `Provenance` guarda `extractor="pdf"`, `extractor_version="1.0"`, `source_id`, `source_revision` y atributos `engine="pypdf"`, `engine_version`, `mode="plain"`, `page` y `rotation` si existe.
- `Block.attributes` registra `engine`, `engine_version`, `mode`, `characters` y `rotation` cuando aplica. El digest de configuración de la revisión incluye motor, versión de `pypdf`, política versionada, límites públicos y límites internos del parser; cambiar versión o cuota crea otra revisión.
- El texto del backend se conserva con acentos, símbolos y saltos que `pypdf` proporcione; solo se recorta espacio exterior para el bloque. El kind `pdf_page` está protegido de las reglas de prosa de la normalización conservadora para no reescribir el texto del backend. No se normaliza Unicode ni se reparan CIDs, ligaduras, orden de lectura, columnas, tablas o geometría.
- Los metadatos (`/Info`, título, autor, XMP) no se tratan como texto de página y no se incorporan a bloques ni vistas. No se usan para decidir cobertura. Tampoco se interpreta la fecha de modificación como contenido.

La cobertura se registra en un diagnóstico `PDF_COVERAGE` de severidad `INFO` con `details.coverage`:

```json
{
  "schema_version": "1.0",
  "engine": "pypdf",
  "engine_version": "7.1.0",
  "mode": "plain",
  "policy_version": "pdf-basic-coverage-1.1",
  "total_pages": 2,
  "pages_with_text": 1,
  "pages_empty": 0,
  "pages_image_only": 1,
  "pages_vector_only": 0,
  "pages_uncertain": 0,
  "pages_failed": 0,
  "pages_without_text": 1,
  "complete": false,
  "partial": true,
  "pages": [
    {"page": 1, "status": "text", "characters": 26, "has_images": null,
     "rotation": null, "reason": null},
    {"page": 2, "status": "image_only", "characters": 0, "has_images": true,
     "rotation": null, "reason": "image_without_text"}
  ]
}
```

El número de caracteres es una métrica de cobertura, no prueba de fidelidad. El reporte por página no contiene texto fuente.

## Clasificación por página y parcialidad

| Estado | Evidencia | Diagnóstico | ¿Material? |
| --- | --- | --- | --- |
| `text` | Texto extraído con al menos un carácter utilizable no control | Sin diagnóstico de página; bloque `pdf_page` | No; extraída |
| `empty` | Sin texto, sin imágenes y sin operaciones de contenido (o solo espacios) | `PDF_PAGE_EMPTY` (`INFO`) | No; página vacía legítima |
| `image_only` | Sin texto; operador `Do` que usa un XObject `/Subtype /Image`, o imagen inline en el contenido | `PDF_PAGE_IMAGE_ONLY` (`WARNING`) | Sí |
| `vector_only` | Sin texto ni imágenes; operaciones de dibujo sin operadores de texto | `PDF_PAGE_VECTOR_ONLY` (`WARNING`) | Sí |
| `uncertain` | Recursos/contenido no inspeccionables, XObject invocado no resoluble o Form XObject de contenido desconocido, operadores de texto sin texto utilizable o texto con solo caracteres inutilizables | `PDF_PAGE_UNCERTAIN` (`WARNING`) | Sí |
| `failed` | Excepción aislada al obtener/extraer texto de la página | `PDF_PAGE_EXTRACTION_FAILED` (`ERROR`) | Sí |

- **Página vacía:** solo se considera `empty` con evidencia de ausencia de operaciones/imágenes; una página vacía legítima en un documento con texto no fuerza parcialidad. No se usa como prueba automática de escaneo.
- Una imagen declarada en `/Resources/XObject` pero nunca invocada con `Do` no cuenta como contenido de página. Esta corrección usa la política `pdf-basic-coverage-1.1`, por lo que cambia la identidad de revisión aunque el texto extraído no cambie.
- **Documento mixto:** si hay texto en alguna página y alguna página material (`image_only`, `vector_only`, `uncertain` o `failed`), la revisión es `partial=True`, los bloques de texto conservan sus páginas y cada página material lleva un bloque hoja parcial `kind="pdf_page"` sin texto con su localizador, página y atributos de estado/motivo. Se añade `PDF_PARTIAL_EXTRACTION` (`WARNING`).
- **Gate:** el pipeline rechaza por defecto una revisión parcial con `PARTIAL_DOCUMENT`. Con `allow_partial_documents: true`, la revisión parcial se conserva en `SnapshotStore` y el reporte la marca `not_assigned`/`PARTIAL_DOCUMENT`; nunca se exporta al corpus de entrenamiento ni obtiene split. Calidad, permisos, `verify_run` y vistas siguen aplicándose.
- **Sin capa textual:** si ninguna página tiene texto utilizable, el extractor no fabrica texto y devuelve `FAILED`. Si hay páginas con imagen/trazado/vacías o una mezcla con páginas fallidas, el primer diagnóstico es `PDF_NO_TEXT_LAYER`; si todas las páginas fallaron al procesarse, `DOCUMENT_CORRUPTED`. No se crea snapshot ni bloque a partir de metadatos o imágenes.
- **Capa textual sobre imagen:** si la página contiene texto extraíble y también una imagen, se extrae únicamente la capa textual existente; no se inspeccionan píxeles ni se ejecuta reconocimiento.

## Límites y seguridad del parser

`PdfExtractor` aplica un perfil acotado por parseo con `pypdf.apply_configuration(...)` y `strict=True`:

- tamaño de archivo `extraction.max_bytes` (por defecto 16 MiB); superarlo da `DOCUMENT_TOO_LARGE`;
- `max_pages` páginas; `max_stream_bytes` para streams declarados y decodificación (`Flate`, `LZW`, `RunLength`, `Brotli`, `JBIG2`, `Flate` con predictor, streams basados en array, buffers de imagen);
- `max_output_chars` para texto extraído por página y acumulado;
- límites internos versionados: recuperación de objetos raíz 100, entradas xref `min(2.000.000, max(10.000, max_pages * 200))`, 20.000 elementos por array/diccionario, árbol de páginas `max_pages * 2 + 64` entradas y profundidad 64, 500 invocaciones de Form XObject por extracción, 16 filtros por stream, 200.000 operaciones de análisis de contenido, XMP/outlines/formularios/destinos acotados y `jbig2dec_binary=None`.

Todos los errores de límite del parser se traducen a `RESOURCE_LIMIT` sin documento. Los errores de lectura estructural se traducen a `DOCUMENT_CORRUPTED`; los de cifrado a `DOCUMENT_ENCRYPTED`; la ausencia de la dependencia a `DEPENDENCY_MISSING`. No se usa el original para escritura ni se crean copias temporales.

## Diagnósticos

`PDF_COVERAGE`, `PDF_PAGE_EMPTY`, `PDF_PAGE_IMAGE_ONLY`, `PDF_PAGE_VECTOR_ONLY`, `PDF_PAGE_UNCERTAIN`, `PDF_PAGE_EXTRACTION_FAILED`, `PDF_PARTIAL_EXTRACTION`, `PDF_NO_TEXT_LAYER`, `DOCUMENT_ENCRYPTED`, `DOCUMENT_CORRUPTED`, `DOCUMENT_TOO_LARGE`, `RESOURCE_LIMIT`, `DEPENDENCY_MISSING`, `FORMAT_MISMATCH`, `DOCUMENT_ID_REQUIRED`. Con `character_diagnostics: true` se añaden `PDF_CHARACTER_DIAGNOSTICS`, `PDF_CHARACTER_MAPPING_UNCERTAIN` y, si se agota el presupuesto, `PDF_CHARACTER_INSPECTION_LIMIT`; su contrato está en [pdf-characters.md](pdf-characters.md). Con `character_recovery: true` se añade `PDF_CHARACTER_RECOVERY` y `PDF_COVERAGE` pasa a esquema `1.3` con resumen de recuperación; el detalle está en [pdf-recovery.md](pdf-recovery.md). Con `repair: true` se añade `PDF_STRUCTURAL_REPAIR` (recibo y linaje de copia temporal) sin bytes ni texto; ver [pdf-repair.md](pdf-repair.md). Los diagnósticos incluyen códigos, página/localizador, conteos y, como máximo, el tipo de excepción en páginas fallidas; no incorporan el texto extraído ni metadatos del PDF. `OCR_FORBIDDEN` sigue reservado a la validación de configuración.

## Verificación

`tests/data/test_pdf.py` (10 pruebas, fixtures sintéticos construidos en el propio test) cubre:

- PDF digital multipágina con metadatos ignorados, procedencia/página/localizador, rotación, `DocumentIR` 1.1, snapshot roundtrip, vistas TXT/Markdown verificadas y cambio de digest por cuota;
- capa textual preexistente sobre imagen leída sin reconocimiento;
- imagen-only, trazado vectorial, vacío legítimo, documento con texto + vacío (completo), mixto texto + imagen (parcial con bloque parcial), texto + operadores sin texto (uncertain) y ausencia total de capa textual;
- cifrado, truncado, basura estructural, firma incorrecta y `document_id` ausente;
- cuotas de páginas, stream expansivo (bomba zlib), salida, bytes y preflight de inventario sin modificar originales;
- instrumentación de importaciones OCR/visión/render/red y de `subprocess`/`os.system`/`os.popen`/`socket` sin invocaciones;
- validación de configuración, digest efectivo histórico y `OCR_FORBIDDEN`;
- pipeline con `SnapshotStore`, permisos, split nulo, rechazo por parcialidad, `allow_partial_documents`, `verify_run` y ausencia de texto rechazado en JSONL;
- import ligero sin `pypdf`.

Resultado con Python 3.13.12 tras la estabilización XML/PDF: la suite `tests/data` pasa **118 pruebas** (108 fuera de `test_pdf.py` y 10 de PDF) con dependencias de prueba en caché y `uv --offline`. `uv lock --check --offline` y `git diff --check` también pasaron. No se ejecutaron OCR, renderizado, red, modelos ni PDFs externos.

## Límites y decisiones pendientes

El perfil opt-in de elementos textuales de CORPUS-19 se describe en [pdf-elements.md](pdf-elements.md); este modo básico no lo activa.

- **No implementado en este lote básico:** OCR, visión, renderizado, extracción de imágenes, modelos, red; layout geométrico, columnas/tablas, rotación reconstruida por geometría, compresión de texto o metadatos como contenido, y PDFs protegidos. `rotation` se registra, pero no se reordena el texto en el modo básico. El fallback textual opt-in de CORPUS-13, el diagnóstico de caracteres opt-in de CORPUS-14, la recuperación determinista opt-in de CORPUS-15, la reparación estructural opt-in de CORPUS-16, el orden geométrico opt-in de CORPUS-17 y la estructura opt-in de CORPUS-18 están documentados aparte; sin activarlos, este contrato conserva sus revisiones. `pikepdf` queda diferido y `qpdf` es el único adaptador opcional activo.
- `pypdf` no demuestra fidelidad de Unicode, orden de lectura, tablas o geometría; el texto disponible se conserva sin reparación y la cobertura solo mide páginas/caracteres, no corrección semántica.
- La política de materialidad es conservadora y binaria: un `image_only`, `vector_only`, `uncertain` o `failed` en un documento con texto lo marca parcial; una página `empty` sin operaciones no lo hace. El mantenedor decidió conservar este gate sin umbral numérico porque no hay corpus PDF autorizado y etiquetado por página para calibrarlo. La política exacta de páginas vacías podrá revisarse cuando exista esa evidencia.
- Los límites de CPU/memoria están acotados por configuración del parser, pero no existe timeout duro de CPU ni aislamiento en proceso separado en este lote; si se aceptan PDFs no confiables a gran escala, debe revisarse el aislamiento y medirse memoria/tiempo con corpus hostil representativo. No se afirma un benchmark de rendimiento ni equivalencia entre motores.
- No se valida autenticidad/firma digital del PDF, ni se interpreta permiso de entrenamiento/publicación desde la extracción. La calidad de contenido sigue sin calibrar; `verify_run` verifica integridad, no veracidad.
- El lock incorpora `pypdf` 7.1.0 con URL/hash de rueda y sdist de la caché offline; su lock actualizado no añade dependencias transitivas. Cualquier cambio de versión mayor debe revisar `Configuration`/límites y esta documentación.
