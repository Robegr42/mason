# HTML y XHTML local: parser seguro, perfiles y DocumentIR (CORPUS-08)

CORPUS-08 añade extracción local de HTML y XHTML a `DocumentIR` 1.1, con árbol de bloques ordenado, procedencia determinista, diagnósticos tipados y límites comprobables. No hay navegador, ejecución de JavaScript/CSS, resolución de entidades externas, acceso a red, lectura de recursos referenciados, OCR, modelos ni permisos implícitos. Las rutas TXT y Markdown de CORPUS-03 a 07 conservan su contrato y sus manifiestos históricos.

## Dependencia y parser seleccionados

- **HTML:** `html.parser` de la biblioteca estándar (`HTMLParser`, `convert_charrefs=True`) con un árbol DOM propio acotado y reglas explícitas de cierre implícito para `p`, encabezados, `li`, `dt`/`dd`, `td`/`th`, `tr`, secciones de tabla y `option`.
- **XHTML:** `xml.parsers.expat` de la biblioteca estándar como XML estricto; se prohíben DTD, declaraciones de entidades, notaciones, entidades no parseadas y referencias externas. El root debe ser `html`.
- **Sin dependencia nueva:** no se modifican `pyproject.toml` ni `uv.lock`. La decisión se tomó tras evaluar fixtures con Python 3.13 en el entorno offline:
  - `lxml` no está disponible para Python 3.13 en la caché offline (solo cp312/cp314) y no figuraba en el lock; añadirlo exigiría una dependencia compilada y una resolución no disponible sin red.
  - `tinyhtml5` 2.1.0 es puro Python y MIT, pero añade dependencia directa y transitiva (`webencodings`) y requiere rehacer el lock offline; los fixtures necesarios de recuperación de HTML roto, entidades, scripts y límites quedan cubiertos con `html.parser` + recuperación explícita.
  - `html.parser` y `expat` son biblioteca estándar, se importan de forma perezosa dentro del extractor y no cargan runtimes de modelos ni parsers opcionales al importar `mason.data`.
- **Límite de fidelidad:** no se afirma conformidad HTML5 completa ni equivalencia con un navegador. No hay agencia de adopción completa, foster parenting, cálculo de CSS externo ni DOM vivo. Los documentos que el árbol acotado no puede interpretar con seguridad fallan o se diagnostican; no se oculta la pérdida.

## Configuración explícita

El inventario sigue clasificando HTML/XHTML textual como `InventoryEntry.format == "text"`. El enrutamiento exige `extraction.formats`:

```yaml
data_curation:
  extraction:
    formats: ["html", "xhtml"]     # subconjunto único de html/markdown/txt/xhtml
    max_bytes: 16777216
    html:
      profile: "document"          # "document" (defecto) | "article" (opt-in)
      max_nodes: 100000
      max_depth: 64
      max_attributes: 64
      max_attribute_chars: 4096
      max_entities: 100000
      max_output_chars: 16777216
      max_link_chars: 4096
  views:
    training_corpus:
      output:
        text_format: "plain"       # "plain" (TXT multibloque) | "markdown"
```

- `formats` es una lista única, no vacía y se normaliza ordenada. Las claves `formats` y `html` nuevas solo entran en el `effective_sha256` cuando difieren del perfil TXT histórico; las configuraciones TXT/Markdown anteriores conservan su digest si no usan HTML.
- Las opciones `html` solo pueden declararse si `formats` incluye `html` o `xhtml`; un perfil desconocido o límite no positivo falla como `CONFIG_INVALID`. Cambiar `profile` u otra opción cambia `config_sha256` de la revisión y el `effective_sha256` de la configuración.
- `.html`/`.htm` solicitan `html`; `.xhtml` solicita `xhtml`. Sin el formato explícito correspondiente se rechazan como `UNSUPPORTED_FORMAT` y nunca se entregan a `PlaintextExtractor`.
- Antes de despachar se comprueban bytes, cuota, raíz autorizada y SHA-256. El extractor exige UTF-8 estricto (BOM UTF-8 opcional), rechaza controles binarios y normaliza CRLF/CR a LF con diagnóstico.

### Inventario y preflight

- `.html`, `.htm` y `.xhtml` con bytes binarios o extensión falsa se rechazan en inventario (`FORMAT_MISMATCH`, `FORMAT_UNKNOWN`).
- `.xhtml` recibe además preflight XML endurecido en `scanner.py`: DTD/entidad externa produce `XML_FORBIDDEN_DECLARATION`; XML malformado produce `XML_INVALID`; tamaño/profundidad excesivos usan los límites XML existentes. En esas rutas el archivo no se reextrae ni se transforma en HTML tolerante.
- Un `.xhtml` malformado detectado directamente por `XhtmlExtractor` falla como `DOCUMENT_CORRUPTED`; una declaración DTD/entidad o referencia externa falla como `XML_UNSAFE`. No existe fallback silencioso a HTML.

## Perfiles y política de contenido

La política se registra con versión (`document-conservative-1.0`, `article-1.0`) y se incluye en la configuración de revisión.

### Exclusiones globales

Siempre se excluye su subárbol y se cuenta el motivo sin guardar el texto:

| Categoría | Elementos / condición |
|---|---|
| `script`, `style`, `template` | Sin texto visible; nunca se ejecutan. |
| `embedded` | `iframe`, `frame`, `frameset`, `object`, `embed`, `applet`, `canvas`, `svg`. |
| `media` | `audio`, `video`, `source`, `track` (no se leen recursos). |
| `head` / `metadata` | `head` completo; `title`, `meta`, `link`, `base` fuera de `head`. |
| `control` | `button`, `input`, `select`, `option`, `optgroup`, `textarea`, `datalist`, `progress`, `meter`, `output`. |
| `hidden` | `hidden`, `aria-hidden="true"`, `inert`, o `style` inline con declaración exacta `display: none` / `visibility: hidden`/`collapse`. |

El CSS inline solo se inspecciona como texto local para esas dos propiedades; no se interpreta CSS, no se descargan hojas y no se afirma visibilidad calculada. Un elemento con clase/id dudoso (`hidden`, `visually-hidden`, `sr-only`, `d-none`, `invisible`) **se conserva** y emite `HTML_VISIBILITY_AMBIGUOUS` (warning), de modo que la calidad exige revisión en lugar de declarar ausencia con certeza.

### Perfil `document` (por defecto, conservador)

Conserva `nav`, `header`, `footer`, `aside`, `main`, `article`, `form` (con sus controles excluidos) y `noscript`: un índice, prólogo, nota o encabezado de libro no se elimina por heurísticas de página web. No hay deduplicación por repetición de texto ni umbral de longitud/enlaces.

### Perfil `article` (opt-in)

Además de las exclusiones globales, suprime ruido con evidencia local versionada:

- etiquetas `nav`, `aside`, `header`, `footer`, `form`, `menu`, `noscript`;
- roles ARIA `navigation`, `banner`, `contentinfo`, `complementary`, `search`, `menu`, `menubar`, `toolbar`;
- tokens exactos de `class`/`id`: `nav`, `navigation`, `menu`, `menubar`, `breadcrumb`, `breadcrumbs`, `site-header`, `site-footer`, `cookie-banner`, `cookie-notice`, `sidebar`, `skip-link`.

Excepciones para no perder contenido editorial: `header`/`footer` dentro de `article`/`main` se conservan; `aside` y otros nodos con marca de nota (`role=doc-footnote|doc-endnote|note`, tokens de clase `note`/`footnote`/`endnote`/`rearnote` o `epub:type` equivalente) se conservan. `article` no aplica reglas a URLs, no usa texto repetido como señal y no elimina párrafos repetidos; cada exclusión se cuenta por categoría en `HTML_EXCLUDED_CONTENT` sin registrar texto ni destinos.

## DOM a DocumentIR 1.1

Se reutilizan los `kind` compartidos con CORPUS-07 y los renderizadores TXT/Markdown existentes. Un padre tiene hijos o texto, nunca ambos; cada hoja lleva `Provenance(source_id, source_revision, locator, extractor, extractor_version="1.0")`.

| Elemento HTML/XHTML | `kind` | Atributos / reglas |
|---|---|---|
| `h1`–`h6` | `heading` | `level` 1–6; hoja si solo hay texto; contenedor con hijos inline si hay enlace/código/imagen. |
| `p`, `dt`, `dd`, `address`, `figcaption`, `legend`, `summary`, `caption` | `paragraph` | Texto inline normalizado; `caption` de tabla se emite como párrafo hermano antes de la tabla. |
| `ul` / `ol` → `li` | `list` → `list_item` | `ordered: bool`; `start` en listas ordenadas. Contenido de cada ítem en orden. |
| `blockquote` | `blockquote` | Contenedor de bloques. |
| `table` → `tr` → `th`/`td` | `table` → `table_row` → `table_cell` | Fila con `header` y `column_count`; celda con `column`, `header`, `align` opcional. `thead` marca filas de encabezado. `colspan`/`rowspan` se diagnostican sin expandirse. |
| `pre` (con o sin `code`) | `code` | Texto exacto con espacios y saltos; `language` si `class` contiene `language-x`/`lang-x` seguro. |
| `br` | — | Salto de línea dentro del texto inline; se conserva como `\n`. |
| `a` | `link` | Texto visible como `text`; `href` saneado en atributos; si es inseguro o demasiado largo se omite el atributo con `HTML_UNSAFE_DESTINATION`. |
| `img` | `image` | `alt` explícito como texto; `src` saneado; sin `alt` se omite con `HTML_IMAGE_WITHOUT_ALT`. |
| `code` inline | `code_span` | Texto exacto del código inline; no se normaliza su espaciado. |
| texto / énfasis / presentación | `inline_text` o hoja del bloque | Se conserva el texto visible; el marcado de presentación se aplana. |
| elemento desconocido | contenedor | Se recorren sus hijos sin perder texto y se cuenta en `HTML_UNKNOWN_ELEMENTS_PRESERVED`. |

- Las entidades HTML se decodifican de forma determinista con las tablas de la biblioteca estándar; las numéricas inválidas generan U+FFFD con `HTML_INVALID_CHARACTER_REFERENCE` (warning). XHTML solo admite las cinco entidades XML predefinidas y referencias numéricas; una entidad HTML nombrada como `&nbsp;` sin DTD falla como XML estricto.
- Los espacios HTML colapsan en prosa, encabezados y celdas; `pre`/`code` conservan espacios y saltos exactos. Las celdas vacías no crean hoja pero mantienen `column`/`column_count`; `hr` y nodos sin texto se omiten con conteo.
- No se introduce texto de scripts, estilos, iframes, formularios excluidos, controles ni URLs como contenido textual. Los destinos de enlace/imagen usan la misma política que Markdown: se permiten `http`, `https`, `mailto` y rutas relativas; se rechazan vacíos, controles, esquemas como `javascript:`/`file:`/`data:` y longitudes mayores que `max_link_chars`. Un destino guardado no concede permiso ni se recupera.
- Localizadores: `html:<ruta>` con índices de hijos del árbol (`html:0.1.3`), párrafos sintéticos de texto suelto `<ruta>/t<n>` y hojas inline `<ruta>/i<n>`. Son estables para la misma entrada y configuración; IDs de bloque derivan de `stable_block_id(document_id, locator)`.

## Seguridad y límites comprobables

- No se ejecuta JavaScript, CSS, código nativo ni comandos; no se abre navegador; no se llama a `urllib`/`socket` ni a archivos referenciados por URLs. En XHTML, `expat` no resuelve entidades externas y los handlers de DTD/entidad/notación abortan antes de cualquier lectura.
- Límites aplicados antes y durante el parseo: `max_bytes`, `max_nodes` (elementos + nodos de texto fusionados), `max_depth` (DOM e IR), `max_attributes` por elemento, `max_attribute_chars` por atributo, `max_entities` referencias en la fuente, `max_output_chars` texto de hojas y `max_link_chars` destinos. Los excesos devuelven `RESOURCE_LIMIT` con `details.limit`/`max` (o `TEXT_SIZE_LIMIT` si excede bytes) y no generan documento.
- Los diagnósticos no incluyen texto fuente ni URLs completas: `HTML_MALFORMED_RECOVERED` (warning), `HTML_EXCLUDED_CONTENT` (info con conteos por categoría), `HTML_VISIBILITY_AMBIGUOUS` (warning), `HTML_UNSAFE_DESTINATION` (warning), `HTML_IMAGE_WITHOUT_ALT`, `HTML_EMPTY_BLOCK_OMITTED`, `HTML_TABLE_SPANS_NOT_EXPANDED`, `HTML_UNKNOWN_ELEMENTS_PRESERVED`, `HTML_INVALID_CHARACTER_REFERENCE`, `HTML_PARSED` (info, parser/perfil/versión/conteos) y `REPLACEMENT_CHARACTER` (warning, documento parcial si la fuente contiene U+FFFD). Fallos: `TEXT_SIZE_LIMIT`, `TEXT_CODEC` (info), `NEWLINES_NORMALIZED` (info), `DECODE_ERROR`, `BINARY_CONTROL`, `EMPTY_TEXT`, `DOCUMENT_ID_REQUIRED`, `RESOURCE_LIMIT`, `XML_UNSAFE`, `DOCUMENT_CORRUPTED`.
- Un aviso de calidad (`HTML_MALFORMED_RECOVERED`, destino inseguro o visibilidad ambigua) hace que el pipeline marque el documento para revisión (`not_assigned`), conservando el snapshot si la extracción fue completa.

## Revisión, pipeline y vistas

- `source_sha256` es el SHA-256 de los bytes originales; `derived_sha256` es `mason-leaves-1` sobre hojas ordenadas; `snapshot_sha256` cubre el `Document` completo. El `config_sha256` incluye parser, perfil, reglas, límites y versión del parser/entorno; un perfil `article` distinto o un cambio de texto/estructura produce revisión nueva. Los spans se resuelven contra hojas del snapshot, nunca contra HTML crudo ni contra una vista.
- En el pipeline, un formato no TXT usa manifiestos/reportes `1.1` (`document-corpus 1.1`), extractor de manifiesto `html`, `xhtml` o `mixed`, y registros JSONL `1.2` con `text_view` TXT/Markdown. `verify_run` regenera la vista desde el snapshot y compara texto y digest; los runs TXT/Markdown anteriores siguen verificándose sin migración.
- `render_document_txt` y `render_document_markdown` leen solo el `Document`/snapshot (no reparsean HTML). `text_format: plain` produce la vista TXT multibloque; `text_format: markdown` reutiliza el serializador Markdown existente sobre el IR.
- `training_corpus` sigue exigiendo `SourceRecord` aceptado, permiso explícito `training=allowed`, split explícito (`null` no es `train`), calidad aceptada y documento no parcial. Extraer HTML, guardar un snapshot o excluir ruido no concede permiso de entrenamiento, autoridad normativa ni transmisión remota.

## Límites y decisiones abiertas

- El parser HTML no es un navegador ni un treebuilder HTML5 completo; no modela agencia de adopción, foster parenting, scripts que generan DOM, CSS externo, Shadow DOM ni estado de UI. Los casos dudosos se marcan para revisión; no se promete fidelidad byte a byte del HTML.
- El perfil `article` es opt-in y puede perder contenido editorial si se aplica a libros o páginas con marcas de navegación mal usadas; un consumidor constitucional no debe heredar su filtrado por la mera existencia de la vista.
- No hay EPUB/ZIP/spine, DRM, MathML semántico ni extracción de texto de imágenes (CORPUS-09); no hay OCR, modelos, red, navegador, CLI de datos nueva, Task API ni autenticación multiusuario. La retención, licencia y autorización de publicación siguen siendo decisiones del proyecto.
- No se ejecutó la suite constitucional; la verificación de este lote es la suite `tests/data` con Python 3.13 y fixtures sintéticos.
