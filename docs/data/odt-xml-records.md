# ODT, XML/FB2 y formatos ligeros (CORPUS-11)

CORPUS-11 añade extracción local y trazable de ODT, FB2, XML con perfil explícito de campos y registros JSON/JSONL/CSV/TSV con selección explícita de campos. Los extractores producen `DocumentIR` 1.1, conservan la procedencia por localizador y reutilizan el pipeline documental existente, los snapshots, las vistas TXT/Markdown, la calidad, los permisos y `verify_run`. No hay CLI de datos, OCR, red, modelos ni conversión externa. Texto extraíble no implica permiso de entrenamiento, autoridad normativa ni publicación.

## Selección y configuración

Todos los formatos nuevos son opt-in mediante `data_curation.extraction.formats`. La API Python equivalente es `ExtractionConfig` con `RecordsExtractionConfig`, `XmlFieldConfig` y `XmlExtractionConfig`. Ejemplo:

```yaml
schema_version: "1.1"
project:
  id: "proj1"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.odt", "*.fb2", "*.xml", "*.json", "*.jsonl", "*.csv", "*.tsv"]
data_curation:
  extraction:
    formats: ["csv", "fb2", "json", "jsonl", "odt", "tsv", "xml"]
    records:
      fields: ["title", "body"]     # orden estable de campos seleccionados
      encoding: "utf-8"             # "utf-8" | "utf-8-sig"
      null_values: [""]             # solo CSV/TSV; JSON usa null nativo
      delimiter: null               # null = "," para csv y "\t" para tsv
      header: true                  # solo se admite CSV/TSV con cabecera
      max_records: 100000
      max_output_chars: 16777216
      max_field_chars: 1048576
    xml:
      profile: "fields-2"           # perfil seguro predeterminado
      root: "catalog"               # sin prefijo = sin namespace
      namespaces: {}                # prefijos -> URI exacta, sin acceso a red
      fields:
        - name: "title"
          path: "book/title"        # nombres exactos separados por "/"
        - name: "body"
          path: "book/body"
          include_descendants: false # solo texto directo; true es opt-in
      max_nodes: 100000
      max_depth: 64
      max_output_chars: 16777216
  views:
    document_ir:
      enabled: true
```

- `csv`, `json`, `jsonl` y `tsv` exigen `records.fields` no vacío y único. Si ninguno está activo, la sección `records` debe ser la predeterminada.
- `xml` exige `xml.fields` explícito; `fb2` no lo exige. `xml.fields`/`xml.root` solo pueden declararse con el formato `xml` activo. Los límites `xml.*` también acotan FB2 si está habilitado.
- Las claves nuevas no cambian el `effective_sha256` de configuraciones TXT/Markdown/HTML/EPUB/DOCX históricas cuando no se usan. `formats` sigue siendo una lista única ordenada internamente. `rtf` no está en `ALLOWED_EXTRACTION_FORMATS`.
- El pipeline enruta `.odt`, `.fb2`, `.xml`, `.json`, `.jsonl`, `.csv` y `.tsv` exactamente según la extensión y `formats`; una extensión no habilitada se rechaza como `UNSUPPORTED_FORMAT` sin entregar bytes al extractor. Los extractores se registran solo cuando sus opciones están activas o disponibles.

## ODT

`OdtExtractor` (`mason/data/extractors/odt.py`) valida ZIP con `SafeArchive`, exige `mimetype` exactamente `application/vnd.oasis.opendocument.text` y lee `content.xml` con namespaces ODF conocidos. No depende del orden de miembros del ZIP ni abre recursos externos.

- Recorre `office:body/office:text` en orden real: `text:h` (nivel `text:outline-level` 1–6) → `heading`, `text:p` → `paragraph`, `text:list`/`text:list-item` → `list`/`list_item` (orden detectado desde estilos `list-style` de `content.xml`/`styles.xml`), `table:table` → `table`/`table_row`/`table_cell` con filas de cabecera marcadas si vienen de `table:table-header-rows`, y `text:section` como contenedor. Los estilos y metadatos no se emiten como texto.
- `text:span`, `text:a`, `text:s`, `text:tab`, `text:line-break` y citas de notas conservan texto visible. Las notas se procesan en orden de encuentro después del cuerpo con localizador `odt:content.xml/body[1]/note[n]/p[m]`; una nota sin cuerpo emite `ODT_NOTE_MISSING`.
- Fórmulas (`math:math`), marcos/objetos/imágenes/gráficos (`draw:*`, `office:object*`, `office:annotation*`) y otros elementos no representables se omiten con `ODT_UNSUPPORTED_ELEMENT`; los cambios registrados (`text:tracked-changes`) se marcan con `ODT_TRACKED_CHANGES` y no se reconstruye texto borrado. Partes `Basic/`/`Scripts/` producen `ODT_MACRO_PRESENT` y nunca se ejecutan.
- Límites de archivo/ZIP/XML vienen de `ArchiveLimits`/`ingestion`; los límites de nodos y salida son `max_nodes` y `max_output_chars` (`RESOURCE_LIMIT`). ZIP traversal, symlink, cifrado, cuotas, miembro faltante y DTD/entidades/XInclude devuelven diagnósticos tipados sin efectos fuera del proceso.

## FB2 y XML con perfil de campos

`mason/data/extractors/xml.py` usa `parse_xml_bytes` (Expat con DTD, entidades y XInclude prohibidos, límites de bytes/profundidad/nodos y después `ElementTree` local).

### FB2 (`fb2`)

- Perfil versionado `fb2-1`. Exige raíz local `FictionBook` (`FORMAT_MISMATCH` si no coincide) y produce bloques en orden de documento: título `description/title-info/book-title` como `heading` nivel 1, después cada `body` en orden de aparición.
- Recorre secciones, títulos, párrafos, subtítulos, versos, citas/epígrafes y tablas con localizadores `fb2:body[n]/...`. Los cuerpos con `name` que contiene `notes` marcan sus hojas con `role: "notes"`; las notas quedan en el orden en que aparecen en el FB2, sin inventar enlaces.
- `<binary>` se ignora con `FB2_BINARY_OMITTED`; imágenes y elementos no reconocidos se omiten con `FB2_UNSUPPORTED_ELEMENT`. Un FB2 sin texto extraíble devuelve `EMPTY_TEXT`.

### XML de campos (`xml`)

- Perfil versionado `fields-2` predeterminado. Cada regla tiene `name` único y `path` de segmentos separados por `/`, relativo a la raíz; no se admite XPath, predicados, atributos, `*` ni `//`. `root` comprueba la raíz esperada si se declara. Los segmentos sin prefijo coinciden solo con elementos **sin namespace**; `prefijo:nombre` exige un prefijo declarado en `xml.namespaces` y coincide con su URI exacta. Por ejemplo, `namespaces: {b: "urn:books"}` y `path: "b:book/b:title"`. Las URIs solo se comparan; nunca se descargan.
- Se emiten solo los elementos que coinciden con una ruta seleccionada, en orden de documento; cada hoja es `kind: xml_field` con atributos `field` y `path` y localizador `xml:field[i]/match[j]`. En `fields-2`, cada regla extrae **solo texto directo** del elemento y las colas de sus hijos. El texto de los hijos no se emite salvo que exista una regla para ellos o se declare `include_descendants: true` en esa regla. Esta opción incluye todo el texto del subárbol, incluso hijos no seleccionados; revisar su alcance antes de autorizar vistas de entrenamiento.
- `fields-1` permanece legible solo al declarar `profile: "fields-1"` explícitamente. Conserva nombres locales sin distinguir namespaces y extrae todo el texto descendiente, igual que las revisiones anteriores; no admite `namespaces`, prefijos ni `include_descendants`. El digest de una configuración `fields-1` permanece igual. Migrar a `fields-2` requiere revisar rutas y namespaces, y produce otra revisión.
- Un campo sin coincidencias emite `XML_FIELD_MISSING`; si no hay ningún texto se devuelve `EMPTY_TEXT`. Raíz distinta → `XML_PROFILE_MISMATCH`. DTD, entidades, XInclude y XML malformado no producen documento.
- El `config_sha256` de la revisión incluye perfil, raíz, campos, límites y política; cambiar la selección produce otra revisión.

## JSON/JSONL/CSV/TSV (`records`)

Un archivo produce **un documento** y un bloque por campo seleccionado no vacío. Los campos no seleccionados nunca se concatenan al texto ni aparecen en la vista. Cada hoja es `kind: record_field` (protegida de las reglas de prosa de normalización), con atributos `record_index` (1-based) y `field`, y localizador `records:<formato>/record[n]/field[k]` (posición 1-based en la lista de campos configurada).

- **JSON:** objeto único o array de objetos; cada registro debe ser objeto. `null` se omite; un campo seleccionado ausente o con tipo distinto de texto/null falla con `RECORD_SCHEMA_ERROR`; JSON mal formado, claves duplicadas o constantes no estándar (`NaN`, `Infinity`) fallan con `RECORD_PARSE_ERROR`.
- **JSONL:** una línea no vacía por objeto JSON; las líneas en blanco se ignoran; una línea no objeto falla con `RECORD_SCHEMA_ERROR`. Los índices de registro cuentan solo objetos no vacíos.
- **CSV/TSV:** cabecera obligatoria única y no vacía; los campos seleccionados deben estar en ella. Se usa `csv.reader` estricto con comillas dobles y comillas escapadas; conserva comas, comillas, Unicode y saltos de línea entre comillas. Filas con ancho distinto, cabeceras duplicadas o campo ausente fallan con `RECORD_SCHEMA_ERROR`; CSV/TSV mal formado falla con `RECORD_PARSE_ERROR`. Las celdas cuyo valor bruto está en `null_values` se omiten. `delimiter` permite un carácter seguro; si es `null`, CSV usa `,` y TSV `\t`.
- `encoding` admite UTF-8 estricto (`utf-8`) o UTF-8 con BOM (`utf-8-sig`); cualquier byte inválido falla con `DECODE_ERROR`. U+FFFD produce un documento parcial con `REPLACEMENT_CHARACTER` y exige `allow_partial_documents` para conservarse; controles binarios fallan con `BINARY_CONTROL`.
- Límites explícitos `max_records`, `max_output_chars` y `max_field_chars` devuelven `RESOURCE_LIMIT`. Un archivo sin registros o sin textos seleccionados devuelve `EMPTY_TEXT`. Cambiar campos, codificación, delimitador, nulos o límites cambia el `config_sha256` de la revisión.

Un documento por archivo mantiene compatibilidad con `SourceRecord`, `document_id` y los manifiestos actuales. Un documento por fila requeriría un contrato nuevo de identidades y manifiestos; no se implementa aquí.

## Frontera de ingesta

El inventario reconoce las extensiones nuevas y compatibles con el contenido: `.odt` debe ser ZIP; `.fb2`, `.xml`, `.json`, `.jsonl`, `.csv` y `.tsv` deben ser texto válido. `.json` debe empezar por objeto o array; `.jsonl` por objeto; `.fb2` pasa preflight XML y requiere raíz `FictionBook` (`XML_ROOT_MISMATCH`). ODT y XML usan el preflight ZIP/XML acotado (cuotas, CRC, traversal, symlink, cifrado, DTD, entidades, XInclude). Los formatos estructurados `.json`, `.jsonl`, `.csv`, `.tsv` y `.fb2` exigen UTF-8 estricto con BOM UTF-8 opcional; una codificación dudosa o regional se rechaza como `ENCODING_UNDETERMINED` antes de entregar bytes al extractor. La extensión falsa se rechaza con `FORMAT_MISMATCH`. No se infiere permiso ni calidad de la admisibilidad.

## RTF: no soportado

`rtf` no se anuncia en `ALLOWED_EXTRACTION_FORMATS` ni tiene extractor. Se evaluó la opción de añadir un parser externo (por ejemplo `striprtf`, de licencia permisiva y Python puro), pero no está declarado en `pyproject.toml`/`uv.lock` y su incorporación exigiría revisar versión compatible con Python 3.13, licencia, lock offline, límites, cobertura de grupos/codificaciones/objetos y pérdida declarada; no se superó esa revisión ni se aprobó la dependencia. No se usa LibreOffice, Pandoc ni otra conversión externa. Un `.rtf` textual admitido por el inventario llega al pipeline y se rechaza como `UNSUPPORTED_FORMAT`; configurar `formats: ["rtf"]` falla con `CONFIG_INVALID`.

## Diagnósticos y límites

Fallos de contenedor/XML: `FORMAT_MISMATCH`, `DOCUMENT_CORRUPTED`, `ARCHIVE_RESOURCE_MISSING`, `UNSAFE_ARCHIVE_PATH`, `ARCHIVE_LIMIT_EXCEEDED`, `XML_UNSAFE`, `XML_ROOT_MISMATCH`, `XML_PROFILE_MISMATCH`, `XML_FIELD_MISSING`, `XML_EMPTY_FIELD_OMITTED`, `EMPTY_TEXT`, `DECODE_ERROR`, `BINARY_CONTROL`, `DOCUMENT_TOO_LARGE`. Registros: `RECORD_PARSE_ERROR`, `RECORD_SCHEMA_ERROR`, `RESOURCE_LIMIT`. ODT/FB2: `ODT_UNSUPPORTED_ELEMENT`, `ODT_NOTE_MISSING`, `ODT_TRACKED_CHANGES`, `ODT_EMPTY_BLOCK_OMITTED`, `ODT_MACRO_PRESENT`, `FB2_BINARY_OMITTED`, `FB2_UNSUPPORTED_ELEMENT`. Los diagnósticos no incorporan texto fuente ni valores no seleccionados.

No se implementan: XPath/namespaces avanzados ni campos anidados en JSON; CSV sin cabecera o esquemas tipados; documentos por fila; CSS/maquetación/ecuaciones/imágenes en ODT o FB2; RTF; conversión externa; OCR; red; modelos. La selección de campos, el alcance de XML y el modelo de un documento por archivo son la propuesta compatible del plan; cualquier ampliación de esa sintaxis compartida requiere revisión explícita.

## Verificación

`tests/data/test_odt.py` y `tests/data/test_xml_records.py` cubren fixtures sintéticos aceptados y malformados, orden y notas ODT/FB2, XML con campos seleccionados y omisión de no seleccionados, comillas/Unicode/saltos/nulos/cabeceras de JSON/JSONL/CSV/TSV, errores de esquema y límites, seguridad ZIP/XML (traversal, cuota, DTD, entidad, XInclude, root), ingesta/extensiones/UTF-8, **roundtrip** de snapshots, vistas TXT/Markdown, permisos denegados, split nulo, `verify_run`, pipeline multiformato, import ligero sin módulos pesados y RTF no anunciado. Con Python 3.13.12 la suite `tests/data` pasó **106 pruebas**; `uv lock --check --offline` y `git diff --check` no requirieron cambios de dependencias ni detectaron errores. No se ejecutó la suite Constitution ni OCR/red/modelos.
