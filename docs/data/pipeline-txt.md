# Recorrido local TXT/Markdown/HTML/XHTML/EPUB/DOCX/ODT/XML/FB2/registros → DocumentIR → JSONL

Este recorrido Python local y acotado admite TXT y, con configuración explícita, Markdown, HTML, XHTML, EPUB, DOCX, ODT, FB2, XML de campos y registros JSON/JSONL/CSV/TSV: inventario sin enlaces, `SourceRecord` explícito, extracción tipada, snapshots inmutables de `DocumentIR`, manifiestos separados `document_ir` y `training_corpus`, reportes por documento y exportación JSONL UTF-8 o gzip reproducible. Ver `docs/data/markdown.md`, `docs/data/html.md`, `docs/data/epub-docx.md` y `docs/data/odt-xml-records.md` para los contratos de formato. No existe todavía una CLI de datos, Task API, tracker, reanudación transaccional ni segundo runner: el acceso actual es la API Python de `mason.data`.

## API real

```python
from mason.data import SplitAssignment, load_config_yaml, run_pipeline_yaml

config = load_config_yaml("pipeline.yaml", authorized_root="/ruta/al/proyecto")
result = run_pipeline_yaml(
    "pipeline.yaml",
    authorized_root="/ruta/al/proyecto",
    run_id="run-001",
    sources={"docs/libro.txt": source_record},
    splits={"docs/libro.txt": SplitAssignment(split=None)},
)
print(result.run_dir, result.report.complete)
```

También están disponibles `load_config_data(data, base_dir=..., authorized_root=...)` para construir `PipelineConfig` desde Python y `run_pipeline(config, run_id=..., sources=..., splits=...)` para reutilizar una configuración ya validada. `sources` es un mapeo ruta relativa POSIX → `SourceRecord`; `splits` es opcional y solo aplica a rutas con `SourceRecord`. Un split asignado a una ruta sin registro se rechaza antes de ejecutar. Una ruta de `splits` sin `SourceRecord` o una ruta desconocida en inventario no concede permisos; los archivos descubiertos sin registro se reportan como `SOURCE_RECORD_MISSING`.

El resultado (`PipelineResult`) contiene `run_id`, `run_dir`, el `RunReport` verificado (`report`), `document_ir_manifest` y `training_corpus_manifest` (`None` si la vista de entrenamiento está deshabilitada). Para releer y verificar artefactos de forma independiente se exportan `load_document_ir_manifest`, `load_training_corpus_manifest`, `load_run_report`, `load_report_entries`, `verify_document_ir_manifest`, `verify_training_corpus_manifest` y `verify_run`. `JsonlExporter` e `iter_jsonl_records` cubren escritura y lectura incremental de shards; `SnapshotStore(storage_root, project_id=...)` es el propietario local de snapshots; exige identificar el proyecto en cada instancia.

## Configuración YAML seguro

El esquema implementado es `schema_version: "1.1"`. La carga usa PyYAML con un `SafeLoader` estricto: rechaza anclas, alias, claves de mezcla `<<`, claves duplicadas, claves no textuales y tags no seguros; no usa `yaml.load` sin loader seguro ni `eval`. Además rechaza árboles demasiado grandes o profundos, campos desconocidos, tipos incorrectos, rutas que escapan de la raíz autorizada, `network_access: true`, `allow_remote_processing: true` y cualquier clave o valor que solicite OCR/visión (`OCR_FORBIDDEN`). No existe opción para habilitar OCR. La configuración nunca crea permisos: solo declara rutas, cuotas, extracción y vistas.

Ejemplo mínimo:

```yaml
schema_version: "1.1"
project:
  id: "proj1"
  profile: "general"
  storage_root: "storage"
knowledge_source:
  type: "local"
  path: "docs"
  include: ["*.txt"]
  exclude: []
data_curation:
  ingestion:
    max_file_bytes: 33554432
    max_total_bytes: 268435456
  extraction:
    allow_partial_documents: false
  views:
    document_ir:
      enabled: true
    training_corpus:
      enabled: true
      output:
        format: "jsonl"
        text_format: "plain"
        compression: "gzip"
        include_metadata: true
        max_record_bytes: 33554432
  output_root: "storage/runs"
```

`project.storage_root`, `knowledge_source.path` y `output_root` se resuelven relativos al directorio del YAML (o a `base_dir` en la API Python) y deben quedar dentro de `authorized_root`; por defecto la raíz autorizada es el directorio del YAML. `knowledge_source` acepta `glob` o `include` (no ambos) y `exclude`; por defecto incluye `*.txt`. Solo se admite `knowledge_source.type: local`, `format: jsonl`, `text_format: plain|markdown`, `compression: gzip|none` y `document_ir.enabled: true`. `training_corpus.enabled` es `false` por defecto. `extraction.regional_codec` admite `null` o `cp1252`; `repair_mojibake` exige `repair_expected_sha256` y ambos se delegan en el extractor TXT. `extraction.formats` (por defecto `["txt"]`) selecciona explícitamente un subconjunto único de `csv`, `docx`, `epub`, `fb2`, `html`, `json`, `jsonl`, `markdown`, `odt`, `tsv`, `txt`, `xhtml` y `xml`; las opciones `extraction.markdown` solo pueden aparecer si `formats` incluye `markdown` (ver `markdown.md`), `extraction.html` si incluye `html`, `xhtml` o `epub` (perfil `document`/`article`, límites de parser, ver `html.md`), `extraction.records` si incluye `csv`/`json`/`jsonl`/`tsv` con `fields` explícitos y `extraction.xml` para `xml` con perfil `fields-1` y campos explícitos o límites de `fb2` (ver `odt-xml-records.md`). Las claves nuevas no alteran el digest efectivo de configuraciones TXT/Markdown/HTML/EPUB/DOCX históricas cuando no se usan. Los límites de ingesta y extracción son explícitos y acotados. Las claves nuevas no alteran el `effective_sha256` de las configuraciones TXT históricas cuando no se usan.

La configuración efectiva se canoniza y se digiere en `PipelineConfig.effective_sha256`; ese digest y `schema_version` se registran en manifiestos y reporte. Dos configuraciones con los mismos valores efectivos relativos a la raíz producen el mismo digest.

PyYAML se declara como dependencia directa en `pyproject.toml` y `uv.lock` porque la API de configuración lo necesita para el parser seguro; no se importa al cargar `mason.data` y no arrastra dependencias de modelos o GPU. Su licencia es MIT y compatible con la distribución del proyecto. El import de `yaml` es perezoso dentro de `load_config_yaml`.

## Selección, estados y permisos

Por cada archivo descubierto por el inventario se emite exactamente una entrada de reporte con uno de estos estados:

- `accepted`: documento completo y no vacío, con permiso explícito de entrenamiento, exportado a JSONL y con snapshot.
- `not_assigned`: snapshot `DocumentIR` escrito, pero excluido de `training_corpus` por vista deshabilitada, permiso de entrenamiento ausente, documento parcial o fallo de construcción/exportación del registro. Conserva el motivo y nunca lleva split.
- `rejected`: rechazo esperado de inventario, `SourceRecord` ausente, proyecto/hash/estado incorrecto, formato no textual o parser de formato no habilitado (`UNSUPPORTED_FORMAT`), extracción fallida no técnica, documento parcial no permitido, texto vacío o `document_id` duplicado en la ejecución. Un `.md`/`.markdown` no se trata como TXT por accidente y un `.html`/`.htm`/`.xhtml` no cae a TXT: requieren `extraction.formats` con `markdown` u `html`/`xhtml` respectivamente. `.xhtml` además pasa preflight XML endurecido (`XML_INVALID`, `XML_FORBIDDEN_DECLARATION`). Del mismo modo `.odt`, `.fb2`, `.xml`, `.json`, `.jsonl`, `.csv` y `.tsv` requieren su formato habilitado; `.rtf` no se anuncia y se rechaza como `UNSUPPORTED_FORMAT`.
- `error`: fallo técnico de lectura, extracción inesperada o snapshot; hace que la ejecución no sea `complete`.
- `omitted`: excluido por patrón de política (`include`/`exclude`).
- `alias`: duplicado binario detectado por el inventario; referencia al representante y no se reextrae.

Un documento solo puede entrar en `training_corpus` si el `SourceRecord` asociado coincide en `project_id` y `source_sha256` con el inventario, tiene `status == accepted`, `document_id` no nulo, el archivo es textual en un formato habilitado, el extractor produce un `DocumentIR` completo no vacío, la evaluación de calidad no requiere revisión/abstención ni bloquea la aceptación y existe un permiso `PermissionPurpose.TRAINING` con `PermissionStatus.ALLOWED`. Para TXT el extractor conserva el contrato histórico de una hoja; Markdown y HTML/XHTML producen árboles multibloque verificados con sus serializadores. El bloque genérico `text` del extractor TXT no declara contenido y queda protegido por la normalización: conserva espacios, composición, código y versos sin revisión derivada. Cuando un extractor declara bloques explícitos de prosa y la normalización cambia el texto, la revisión derivada seleccionada conserva el padre extraído en el almacén de snapshots y enlaza su linaje; los estados de calidad usan `rejected`/`not_assigned` con `QUALITY_REJECTED`, `QUALITY_REVIEW_REQUIRED` o `QUALITY_ABSTAINED`. `allow_remote_processing` es independiente y queda denegado en este lote. Un `SourceRecord` con `training` en `REVIEW_REQUIRED`, `UNKNOWN` o `DENIED`, o solo con permiso `KNOWLEDGE`, no se exporta. La inclusión de snapshots en `document_ir` no concede entrenamiento; los rechazos y no asignados permanecen en los reportes y fuera del JSONL.

Los splits se asignan explícitamente con `SplitAssignment(split=None|"train"|"validation"|"test", split_group_id=...)`. `split=None` es no asignado: se serializa como `null` y se contabiliza en `splits.unassigned`; nunca se infiere `train`. No se implementa splitting automático ni deduplicación textual; la normalización conservadora y la evaluación básica de calidad del lote 06 se integran entre extracción y selección de vistas (ver `docs/data/normalization-quality.md`). El único duplicado tratado es el alias binario del inventario del lote 03.

Una ejecución es `complete` si no hay entradas `error` ni snapshots parciales almacenados. Los rechazos y no asignados esperados son contables y no impiden `complete`; un documento parcial con `allow_partial_documents: true` se conserva como snapshot parcial y hace que `document_ir.complete` y el run sean `false`, y nunca entra en entrenamiento.

## Disposición de artefactos

```text
<storage_root>/
  sources/projects/<project_id>/revisions/<revision_id>.json  # snapshot inmutable por proyecto
<output_root>/<run_id>/
  artifacts/document_ir/manifest.json
  artifacts/training_corpus/manifest.json       # solo si la vista está habilitada
  artifacts/training_corpus/corpus-00000.jsonl.gz  # o .jsonl; ausente si no hay aceptados
  reports/run.json
  reports/documents.jsonl
  reports/diagnostics.jsonl
```

`run_id` debe ser un identificador válido y su directorio no puede existir; una colisión falla con `RUN_EXISTS`. Los snapshots se escriben con temporal, `fsync`, enlace atómico sin reemplazo y sincronización de directorio; si ya existe el mismo `revision_id` con bytes idénticos se reutiliza, y con bytes distintos se falla con `SNAPSHOT_CONFLICT`. La lectura verifica tamaño, hash de archivo, hash de snapshot y metadatos de la referencia; alterar un snapshot falla con `SNAPSHOT_HASH_MISMATCH` y no se corrige silenciosamente.

El manifiesto `document_ir` incluye `artifact_type`, esquema, proyecto, run, digest de configuración, pipeline/extractor, `complete`, disposición del almacén y una lista de `{path, snapshot}` con hashes, revisión, `partial` y conteos de snapshots completos/parciales. Cada entrada de snapshot referencia la revisión exacta y no se reconstruye desde el JSONL. Las ejecuciones TXT históricas usan esquema `1.0` (`pipeline: txt-to-corpus`, extractor `plaintext`); las que habilitan Markdown, HTML/XHTML, PDF u otro formato documental o `text_format: markdown` usan esquema `1.1` (`pipeline: document-corpus`, extractor `plaintext`, `markdown`, `html`, `xhtml`, `epub`, `docx`, `odt`, `pdf`, `fb2`, `xml`, `json`, `jsonl`, `csv`, `tsv` o `mixed`) y mantienen los mismos campos. Los verificadores aceptan ambos esquemas.

El manifiesto `training_corpus` es distinto: declara `purpose: training`, la política de autorización (`training`/`allowed`/`accepted`), la política de split (`assignment: explicit`, `null_is_train: false`, sin splitting automático), el enlace con hash al manifiesto `document_ir`, los shards con formato, compresión, esquema, `text_format`, conteos, bytes y hashes finales, y los conteos por split (`train`, `validation`, `test`, `unassigned`). Si no hay registros aceptados no se publica un shard vacío: `shards` es `[]` y los conteos son cero.

`reports/documents.jsonl` tiene una línea canónica por archivo, ordenada por ruta, con estado, motivo, estado de inventario, formato, identidad y hash del snapshot cuando existe, split solo para aceptados y diagnósticos tipados. `reports/diagnostics.jsonl` expande esos diagnósticos por ruta. `reports/run.json` resume conteos de descubiertos/aceptados/no asignados/rechazados/errores/omitidos/alias, conteos por split, motivos y hashes de todos los artefactos. `verify_run` comprueba hashes, enlaces, snapshots, shards, referencias exactas, texto del registro contra el snapshot, splits y reconciliación de conteos; cualquier alteración falla con un código de contrato.

## Registro textual y exportación

Cada línea de shard es un objeto JSON completo y canónico en UTF-8, terminado en `\n`, con `schema_version: "1.1"`, `id` (el `document_id`), `text`, `text_format: "plain"`, `source_refs`, `split_group_id` y `split` (`null` o valor permitido). Se puede leer independientemente con `json.loads` o con `iter_jsonl_records`.

`source_refs` contiene la referencia exacta al snapshot: `source_id`, `source_revision`, `document_id`, `revision_id`, `source_sha256`, `derived_sha256` y `snapshot_sha256`; el `document_id` debe coincidir con `id`. En el modo TXT histórico, `text` es el texto plano íntegro del único bloque de texto del `DocumentIR`, sin títulos, separadores, EOS ni prompts inventados, y el registro conserva el esquema `1.1`. En ejecuciones con Markdown, HTML/XHTML o `text_format: markdown`, el registro usa esquema `1.2`, `text_format: "plain"|"markdown"` y añade `text_view: {format, version, sha256}` con el formato (`txt`/`markdown`), versión del serializador y digest de la vista generada desde el mismo snapshot; `verify_run` regenera la vista y comprueba su texto y digest (ver `markdown.md` y `html.md`). `metadata`, cuando `include_metadata` está activo, solo admite `source_format`, `status: "accepted"` y, si el `SourceRecord` lo aporta, `language`; no incluye rutas privadas ni secretos.

El exportador escribe de forma incremental un registro cada vez, con límite por registro (`max_record_bytes`), en un temporal del directorio de salida. Al finalizar cierra el stream, calcula tamaño y SHA-256 de los bytes finales y publica con `os.replace`; un fallo deja limpio el temporal y no publica un shard parcial. En gzip usa `mtime=0`, nivel 9 y nombre vacío para que los bytes sean reproducibles. `iter_jsonl_records` exige UTF-8 estricto, líneas terminadas en LF sin CRLF, JSON canónico, registro válido y rechaza gzip/truncado/shard alterado. Un fallo de escritura o verificación durante el run elimina el directorio del run recién creado; los snapshots ya escritos conservan su inmutabilidad.

## Verificación local

Comandos usados para este lote con Python 3.13 y PyYAML/markdown-it-py disponibles en caché de `uv`:

```sh
PYTHONPATH=/home/robe/.cache/uv/archive-v0/Td1RO9vkBBP23olNbgxd3:/home/robe/.cache/uv/archive-v0/A65ZErSVf-oLIMucztjzD:/home/robe/.cache/uv/archive-v0/Qr04X0sVzkRA_i-0Hid8E \
/home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 \
  -m unittest discover -s tests/data -v

/home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 -c "import sys; import mason.data; assert not any(x in sys.modules for x in ('torch','transformers','markdown_it','yaml'))"

uv lock --check --offline
git diff --check
```

Resultado de CORPUS-12: **116 pruebas de datos** superadas (106 previas de CORPUS-02 a 11 y 10 nuevas de PDF). Incluye capa textual preexistente, cobertura por página, gate de parcialidad, cifrado/corrupción/cuotas, ausencia de OCR/red/procesos externos, `SnapshotStore`, vistas, permisos y verificación de run. `uv lock --check --offline` y `git diff --check` también pasaron.

La estabilización posterior de XML/PDF añadió dos pruebas de datos y corrigió la clasificación de imágenes PDF declaradas sin uso; la suite `tests/data` actual pasa **118 pruebas** con Python 3.13.12 y `uv --offline`. Ver `docs/data/revision-campos-cobertura-11-12.md`.

Resultado de CORPUS-11: **106 pruebas de datos** superadas (87 previas de CORPUS-02 a 10, 5 nuevas de ODT y 14 de FB2/XML/registros/ingesta/integración). Incluye snapshots y vistas verificadas para cada formato nuevo, permisos y split nulo, seguridad ZIP/XML, selección de campos y ausencia de módulos pesados.

Resultado histórico de CORPUS-08: 80 pruebas de datos superadas (71 previas de CORPUS-02 a 07 y 9 nuevas de HTML/XHTML, seguridad, perfiles, límites e integración). La suite enfocada cubre el recorrido multiarchivo, splits nulos, permisos, estados externos, gzip/JSONL, detección de alteraciones, atomicidad del exportador, YAML hostil, rutas fuera de raíz, límites, Markdown/frontmatter/enlaces/HTML inerte, vistas deterministas, import ligero sin CLI/modelos/OCR/red y verificación multibloque.

## Límites y pendientes

- No hay `mason run`, CLI de datos, Task API, tracker ni integración con el subsistema constitucional; no se añadió una segunda CLI raíz.
- No hay reanudación transaccional ni checkpoints: un run nuevo usa otro `run_id`; los snapshots inmutables pueden reutilizarse por revisión, pero no existe recolección de basura ni política de retención implementada.
- El inventario y los extractores TXT/Markdown procesan cada archivo en memoria con límites explícitos; no se afirma streaming de un archivo individual gigante. El exportador JSONL sí es incremental por registro; los serializadores de vista son por documento.
- Se incorpora extracción Markdown local y vistas TXT/Markdown por documento con dependencia directa `markdown-it-py>=4.0.0,<5.0.0` (licencia MIT, perfil CommonMark + tablas GFM; ver `markdown.md`), extracción HTML/XHTML local con `html.parser` + `expat`, EPUB/DOCX/ODT con ZIP/XML de biblioteca estándar, FB2/XML con perfil de campos y registros JSON/JSONL/CSV/TSV con campos seleccionados (ver `epub-docx.md` y `odt-xml-records.md`), y extracción PDF local básica con `pypdf>=7.1.0,<8.0.0` (licencia BSD-3-Clause, carga perezosa; ver `pdf.md`). RTF no está soportado ni anunciado. No se implementan deduplicación textual, OCR, visión, renderizado, backends alternativos PDF, reparación estructural, layout, red, modelos, embeddings, evaluación avanzada ni exportadores de datasets de instrucciones/preferencias. La normalización conservadora y la calidad básica del lote 06 están integradas; sus reglas, decisiones, métricas y límites están en `docs/data/normalization-quality.md`.
- La licencia, retención, acceso y autorización de publicación son decisiones del proyecto; este recorrido solo hace cumplir permisos explícitos ya presentes en `SourceRecord` y no publica una release ratificada.

La publicación concurrente de snapshots usa un enlace atómico: una revisión ya publicada con bytes distintos produce `SNAPSHOT_CONFLICT` y no se reemplaza. Esta garantía requiere soporte de enlaces duros en el sistema de archivos local.

### Propiedad de snapshots y compatibilidad

Cada instancia de `SnapshotStore` exige `project_id`; rechaza escrituras y referencias de otro proyecto. Las revisiones nuevas se guardan en `sources/projects/<project_id>/revisions/`, incluso cuando varios proyectos comparten `storage_root`. `load(revision_id)` solo busca en el espacio del proyecto; `read(ref)` comprueba proyecto, ruta, identidad y hashes. Se rechazan enlaces simbólicos en la ruta del snapshot. Los verificadores construyen el almacén con el proyecto del manifiesto y verifican que todas las referencias coincidan.

Las referencias y manifiestos anteriores que usan `sources/revisions/` siguen siendo legibles mediante `read(ref)` y los verificadores: se exige un proyecto coincidente y se verifican los bytes y la identidad embebida. `load` no busca automáticamente en esa ruta antigua: se necesita la referencia completa o una migración explícita. La nueva ubicación no reescribe snapshots ni manifiestos previos. El parámetro obligatorio cambia la API Python anterior; los llamadores deben pasar `project_id`. Esto es aislamiento lógico de la API local, no autenticación ni permisos del sistema de archivos; los usuarios con acceso directo al disco pueden leer los archivos y se requiere control de acceso externo. Las comprobaciones de enlaces no ofrecen protección frente a un atacante que modifique simultáneamente los directorios.

## EPUB y DOCX

Desde CORPUS-09/10, `formats` puede incluir `epub` y `docx` además de los formatos textuales. `.epub` y `.docx` deben tener firma ZIP y superar el preflight del inventario; el pipeline registra el extractor real (`epub`/`docx`) en el snapshot y usa `mixed` para una selección múltiple. Se conservan los manifiestos documentales 1.1 y vistas TXT/Markdown verificadas. El contrato y los límites están en [epub-docx.md](epub-docx.md).

## ODT, XML/FB2 y formatos ligeros

Desde CORPUS-11, `formats` puede incluir `odt`, `fb2`, `xml`, `json`, `jsonl`, `csv` y `tsv`. ODT, FB2/XML y registros producen `DocumentIR` 1.1 con localizadores estables y los extractores `odt`, `fb2`, `xml`, `json`, `jsonl`, `csv` o `tsv` (o `mixed`); la selección de campos `records.fields`/`xml.fields` es obligatoria y el texto no seleccionado no entra en la vista. RTF queda expresamente no soportado. El contrato, la configuración, la seguridad y los límites están en [odt-xml-records.md](odt-xml-records.md).

## PDF básico sin OCR

Desde CORPUS-12, `formats` puede incluir `pdf` con la sección opcional `extraction.pdf` (`max_pages`, `max_stream_bytes`, `max_output_chars`). `.pdf` exige firma `%PDF-`, preflight estricto acotado, rechazo de cifrado y cuota de páginas; la extracción usa `pypdf` en modo `plain` solo sobre capas textuales existentes, registra cobertura por página (`PDF_COVERAGE`), ignora metadatos y rechaza por defecto documentos mixtos con páginas materiales sin texto (`PARTIAL_DOCUMENT`). `allow_partial_documents` conserva una revisión `partial=True` sin asignarla a entrenamiento. No hay OCR, visión, renderizado, red, procesos externos, backends alternativos ni layout. El contrato y los límites están en [pdf.md](pdf.md).
