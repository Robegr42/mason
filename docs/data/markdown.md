# Markdown local, DocumentIR y vistas de revisión (CORPUS-07)

CORPUS-07 añade extracción Markdown local a `DocumentIR` 1.1 y exportadores por documento a TXT y Markdown desde el mismo snapshot. No hay OCR, red, modelos ni una vista de entrenamiento que reemplace al snapshot. El HTML embebido en Markdown no se parsea como DOM: queda literal con diagnóstico. Los formatos de entrada HTML/XHTML tienen su propio extractor en `docs/data/html.md` (CORPUS-08). La ruta TXT previa (CORPUS-03 a 06) conserva su comportamiento y sus manifiestos 1.0.

## Dependencia y perfil del parser

- Parser: `markdown-it-py` 4.0.0, declarado como dependencia directa (`markdown-it-py>=4.0.0,<5.0.0`) en `pyproject.toml` y reflejado en `uv.lock`. Licencia MIT, Python >=3.10 (probado en 3.13). Su presencia transitiva anterior por Rich no se usaba como contrato.
- Perfil versionado: `commonmark-gfm-tables-1.0`, preset CommonMark con extensión `table` (perfil `table_profile: gfm`). Se desactivan `linkify`, `typographer` y `breaks`. No se habilitan plugins externos ni fórmulas.
- El import de `markdown-it-py` y de PyYAML es perezoso dentro del extractor/frontmatter; `import mason.data` sigue sin cargar el parser, PyYAML, modelos ni la CLI.
- El parser solo construye tokens locales. No descarga URLs, no ejecuta JavaScript ni código, no resuelve recursos y no concede permisos ni autoridad.

## Configuración explícita

La admisibilidad textual del inventario no cambia: `.md` y `.markdown` válidos en UTF-8 siguen apareciendo como `InventoryEntry.format == "text"`. El enrutamiento se decide por extensión permitida y por configuración explícita:

```yaml
data_curation:
  extraction:
    formats: ["txt", "markdown"]   # por defecto ["txt"]
    max_bytes: 16777216
    markdown:
      table_profile: "gfm"         # único perfil admitido
      frontmatter: "yaml"          # "yaml" | "none"
      max_nodes: 100000
      max_depth: 32
      max_output_chars: 16777216
      max_frontmatter_bytes: 65536
      max_link_chars: 4096
  views:
    training_corpus:
      output:
        text_format: "markdown"    # "plain" | "markdown"
```

- `formats` debe ser una lista única y no vacía de `txt`/`markdown`; internamente se ordena. Las claves `formats` y `markdown` nuevas solo se incluyen en el digest efectivo cuando difieren del perfil TXT histórico, por lo que las configuraciones TXT previas conservan su `effective_sha256`.
- Si `formats` no incluye `markdown`, un `.md`/`.markdown` admisible se rechaza como `UNSUPPORTED_FORMAT` y no se entrega a `PlaintextExtractor`. Si solo se habilita `markdown`, un `.txt` se rechaza igualmente. Una extensión no autorizada nunca concede permiso.
- `formats` incluye `markdown` y `markdown` opciones solo pueden declararse junto a ese formato. `table_profile` solo admite `gfm`; `frontmatter` admite `yaml` o `none`.
- Después del inventario se vuelven a comprobar bytes, cuota, raíz y SHA-256 antes de despachar. El extractor Markdown exige UTF-8 estricto (con BOM UTF-8 opcional), rechaza controles binarios y normaliza CRLF/CR a LF con diagnóstico; un archivo invalidado o modificado no llega al parser.

## Vocabulario AST → IR

Cada nodo es un `Block` 1.1 con `Provenance` (`extractor: markdown`, `extractor_version: 1.0`) y localizador estable `md:<ruta>` (por ejemplo `md:3.0.1`). La ruta es el índice estructural en el árbol; los números de línea originales se conservan en `Provenance.attributes.line_start/line_end`. Un padre tiene hijos o texto, nunca ambos.

| Token Markdown | `kind` | Atributos / estructura |
|---|---|---|
| `heading_open` | `heading` | `level` 1–6; hoja si el inline es texto plano, contenedor con hijos inline si hay enlaces/código/imagen. |
| `paragraph_open` | `paragraph` | Hoja de texto o contenedor de hijos inline. |
| `bullet_list_open` / `ordered_list_open` | `list` | `ordered: bool`; `start` en listas ordenadas. Hijos `list_item`. |
| `list_item_open` | `list_item` | Contenedor de bloques. |
| `blockquote_open` | `blockquote` | Contenedor de bloques. |
| `table_open` / `tr_open` / `th_open` / `td_open` | `table` → `table_row` → `table_cell` | Fila con `header: bool` y `column_count`; celda con `column`, `header` y `align` opcional (`left`, `center`, `right`). |
| `fence` / `code_block` | `code` | `fenced: bool`; `language` si el primer token de info coincide con `[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}`. Conserva el texto exacto, incluida sangría y saltos. |
| `hr` | `thematic_break` | Conserva la línea de marcador (`---`, `***`, etc.) y `attributes.markup`. |
| `html_block` | `unknown` | Texto HTML literal (`attributes.reason: html`) con diagnóstico; nunca se ejecuta. |
| Inline de texto / softbreak / hardbreak / HTML inline | `inline_text` (o `paragraph`/`heading`/`table_cell` hoja si todo es texto) | Se concatenan y conservan el texto visible/decodificado; HTML inline queda literal y cuenta en diagnóstico. |
| `link_open`…`link_close` | `link` | Texto visible en `text`; `href` sanitizado y `title` opcional en atributos. Si el destino es seguro no se recupera. |
| `image` | `image` | Texto alternativo en `text`; `src` sanitizado y `title` opcional. Si no hay alt se omite con diagnóstico. |
| `code_inline` | `code_span` | Texto exacto del código inline. |
| Énfasis (`em`, `strong`, tachado) | — | Se conserva el texto visible; el marcado de presentación se aplana y queda documentado como límite. |

Un `frontmatter` YAML opcional al inicio (`---` … `---`/`...`) produce una hoja `frontmatter` con texto YAML exacto y, si es válido, `attributes.metadata` con datos JSON seguros. Es dato no confiable: no sobrescribe `SourceRecord`, identidad, proyecto, permisos, límites ni configuración. No se incluye en el digest textual como prosa; sí se conserva en el snapshot y en las vistas.

Las celdas vacías no generan hojas (el bloque no admite texto vacío), pero `table_row.column_count` y `table_cell.column` conservan la posición. Los párrafos, encabezados o celdas sin texto se omiten con diagnóstico `MARKDOWN_EMPTY_BLOCK_OMITTED`. Los tipos desconocidos se marcan `unknown` o se conservan como texto con diagnóstico.

## Frontmatter y contenido no confiable

- Perfil `frontmatter: yaml` intenta parsear con un `SafeLoader` propio que rechaza anclas, alias, claves de mezcla `<<`, claves duplicadas, claves no textuales y tags arbitrarios (`!!python/...`, etc.). El tamaño bruto está acotado por `max_frontmatter_bytes`; excederlo falla la extracción con `RESOURCE_LIMIT`. También se acotan nodos/profundidad y se convierten fechas YAML a ISO; valores no JSON se rechazan.
- Si el YAML es inválido o no es un mapeo, el texto bruto se conserva como bloque `frontmatter` con `valid: false` y diagnóstico `MARKDOWN_FRONTMATTER_INVALID` (warning); no se ejecuta nada, no se crean metadatos y la calidad exige revisión.
- Con `frontmatter: none`, los delimitadores se tratan como Markdown ordinario.
- HTML embebido (`html_block`/`html_inline`) se conserva como texto literal con diagnóstico informativo `MARKDOWN_HTML_AS_TEXT`; no hay DOM, scripts, CSS ni iframes. El exportador Markdown escapa `<`/`>` para que la vista tampoco los emita como HTML.
- Los destinos `link`/`image` se sanean sin resolverlos: se rechazan esquemas distintos de `http`, `https`, `mailto` o rutas relativas, controles, vacíos y longitudes mayores que `max_link_chars`. Si se rechaza el destino se conserva el texto visible/alt, se omite el atributo y se emite `MARKDOWN_UNSAFE_DESTINATION` (warning); nunca se emite una petición. Los enlaces externos legítimos se guardan como metadato de la hoja, no como contenido textual en TXT.

## Límites, diagnósticos e identidad

Antes de parsear se aplica `max_bytes`; el parser escanea y se rechaza si hay controles binarios o UTF-8 inválido. Además de bytes se aplican `max_nodes` (tokens e hijos inline), `max_depth` (profundidad de bloques), `max_output_chars` (texto de hojas) y los límites de frontmatter/enlace; los excesos devuelven `RESOURCE_LIMIT` con `details.limit` y no generan documento. `max_*` no necesita configuración explícita para el perfil por defecto.

Diagnósticos propios: `MARKDOWN_PARSED` (info, versión del parser/perfil/conteo de bloques), `MARKDOWN_FRONTMATTER`/`MARKDOWN_FRONTMATTER_INVALID`, `MARKDOWN_HTML_AS_TEXT`, `MARKDOWN_UNSAFE_DESTINATION`, `MARKDOWN_IMAGE_WITHOUT_ALT`, `MARKDOWN_UNSUPPORTED_TOKEN`, `MARKDOWN_EMPTY_BLOCK_OMITTED`, `MARKDOWN_LANGUAGE_FIELD_OMITTED`. Los fallos usan códigos existentes (`TEXT_SIZE_LIMIT`, `DECODE_ERROR`, `BINARY_CONTROL`, `EMPTY_TEXT`, `RESOURCE_LIMIT`, `DOCUMENT_CORRUPTED`, `DEPENDENCY_MISSING`); un U+FFFD en la fuente marca el documento parcial con `REPLACEMENT_CHARACTER`, igual que en TXT. Ningún diagnóstico incluye texto fuente ni destinos completos.

`source_sha256` sigue siendo el SHA-256 de los bytes originales. `derived_sha256` es `mason-leaves-1` sobre las hojas ordenadas del árbol. `snapshot_sha256` cubre el `Document` completo (`Document.snapshot()`). El `config_sha256` de la revisión incluye perfil, límites, versión de `markdown-it-py` y configuración del extractor; cambiar texto, orden, estructura o configuración produce una revisión nueva. Los spans de una revisión anterior no se reanclan a la nueva.

## Vistas por documento

`render_document_txt(document)` y `render_document_markdown(document)` (y `render_document_view(document, format)`) leen solo el `Document` en memoria o recuperado de `SnapshotStore`; no aceptan `Source.content` ni vuelven a parsear el original. Devuelven `DocumentView`:

```python
from mason.data import DocumentView, render_document_markdown, render_document_txt, verify_document_view

txt = render_document_txt(document)       # format="txt", version="1"
md = render_document_markdown(document)  # format="markdown", version="1"
assert txt.revision_id == md.revision_id == document.revision.revision_id
assert txt.view_sha256 != md.view_sha256
verify_document_view(document, md)
```

`DocumentView` (`schema_version: "1.0"`) registra `format`, `version`, `text`, `sha256` de la vista (`view_sha256`), `document_id`, `revision_id`, `derived_sha256` y `snapshot_sha256`; `to_dict`/`from_dict` son estrictos y `verify_document_view` regenera y compara la vista contra el documento (una revisión o vista manipulada falla con `VIEW_HASH_MISMATCH`). El digest de la vista se distingue explícitamente del hash del snapshot y de `source_sha256`.

Reglas de serialización (versión 1):

- Recorrido único de hojas por raíz; cada hoja se marca y un `block_id` repetido falla (`DUPLICATE_BLOCK`). Los padres no aportan texto. El texto de cada hoja aparece una sola vez; los separadores son estructura versionada, no contenido duplicado.
- TXT separa bloques con línea en blanco, listas con viñetas/`1.` e indentación de continuación, citas con sangría de dos espacios, filas de tabla con ` | ` y código con sus líneas/sangría exactas. No incluye URLs de enlaces ni fences.
- Markdown emite encabezados `#`, párrafos escapados, listas con indentación, citas `> `, tablas GFM con separador de alineación (si no hay fila de encabezado usa filas de texto sin tabla), fences con longitud de backticks mayor que cualquier racha del contenido y lenguaje seguro, `[texto](destino)`/`![alt](destino)` solo con destinos sanitizados, `code_span` con fence dinámico, frontmatter con `---`, y HTML/unknown escapado. El texto de cada hoja no se reescribe semánticamente; las celdas con salto de línea se aplanan a espacio en la tabla y el marcado de énfasis no se reconstruye.
- Ambas vistas terminan en `\n` y son deterministas para la misma revisión y versión de reglas. No son fuente de evidencia exacta: para spans se usan las hojas del `DocumentIR`.

`document_plain_text()` sigue siendo la vista estricta histórica de TXT con una única hoja; no acepta árboles multibloque (`TEXT_VIEW_UNAVAILABLE`). La integración de corpus usa los serializadores multibloque solo en modo Markdown/multibloque, con check de `text` y `text_view` contra el mismo snapshot en `verify_run`.

## Integración en el pipeline

- Configuración TXT histórica (`formats` omitido/`["txt"]` y `text_format: plain`): sin cambios; manifiestos/reportes 1.0, extractor `plaintext`, registros JSONL 1.1 y `document_plain_text()`.
- Configuración con `formats` que incluya `markdown` o `text_format: markdown`: manifiestos/reportes 1.1 (`pipeline: document-corpus 1.1`, extractor `markdown`/`mixed`/`plaintext`), registros JSONL 1.2 con `text_view: {format, version, sha256}` y verificación recalcula el serializador correspondiente contra el snapshot. `text_format: markdown` puede serializar cualquier documento del run a vista Markdown; `text_format: plain` usa el serializador TXT multibloque. Ambos exigen permiso `training=allowed`, `SourceRecord` aceptado y split explícito (`null` sigue siendo no asignado, nunca train); la exportación no crea permisos. Los fallos de extracción, revisión de calidad y exportación se registran con estados/motivos separados como antes.
- `verify_run` y `verify_training_corpus_manifest` aceptan manifiestos 1.0 y 1.1, registros 1.1 y 1.2; los runs antiguos siguen legibles y verificables sin migración.

## Límites y decisiones abiertas

- No hay parser EPUB ni extracción de texto visible para HTML embebido dentro de Markdown; ese HTML queda como texto literal con diagnóstico. El formato HTML/XHTML de entrada sí tiene extractor local propio (CORPUS-08, `docs/data/html.md`). No se habilitan fórmulas MathML/LaTeX, tablas distintas de GFM, mapas de origen por columna ni extracción de texto de imágenes.
- El énfasis inline se conserva como texto sin marcas de estilo; no se promete reconstruir el Markdown byte a byte ni recuperar los bytes originales de fences/espacios. Las vistas son derivadas, no fuentes de evidencia.
- La metadata de frontmatter se conserva en `Block.attributes` porque `Document` 1.1 no tiene un campo de metadatos raíz; los consumidores no deben usarla para identidad, autorización ni configuración. El frontmatter aparece como bloque en las vistas.
- `frontmatter` válido no elimina el riesgo de metadatos engañosos; siempre es dato no confiable. La política de enlaces remotos es de no recuperación; no existe permiso de transmisión externa por tener un enlace.
- No hay plan de retención, CLI de datos, Task API, tracker ni autenticación multiusuario; no se ejecutó OCR, modelos, red ni la suite constitucional para este lote.
