# DocumentIR 1.0 y 1.1

`mason.data` implementa un contrato documental en memoria, snapshots canónicos y almacenamiento local inmutable por proyecto (`SnapshotStore` en `docs/data/pipeline-txt.md`). Incluye inventario local, extracción TXT (`plaintext.md`), Markdown (`markdown.md`), HTML/XHTML (`html.md`), EPUB/DOCX (`epub-docx.md`), ODT/XML/FB2 y registros JSON/JSONL/CSV/TSV (`odt-xml-records.md`), extracción PDF básica por página sin OCR (`pdf.md`) y vistas derivadas TXT/Markdown por documento; no implementa autorización de entrenamiento ni vistas de conocimiento/constitucionales. `SourceRecord`, `SourcePermission`, `DocumentRevision` y `EvidenceSpan` siguen siendo los contratos de `mason.contracts`; `Source` vincula un registro con bytes verificados, sin duplicar sus metadatos. El registro admite extractores explícitos (TXT, Markdown, HTML/XHTML, EPUB, DOCX, ODT, PDF, FB2, XML de campos y registros JSON/JSONL/CSV/TSV locales); el extractor PDF usa bloques `pdf_page`, página/localizador por hoja y diagnósticos de cobertura, y no carga `pypdf` al importar el paquete. Las vistas derivadas no sustituyen al snapshot para evidencia exacta y se etiquetan con revisión y digest propios.

## Estructura e identidad

`Document` tiene proyecto, `DocumentRevision`, bloques ordenados, diagnósticos y parcialidad. Cada `Block` tiene ID, tipo, texto o hijos ordenados, una o más procedencias (`source_id`, `source_revision`, locator), localizadores opcionales y parcialidad. Los nodos con hijos no contienen texto; una hoja sin texto debe ser parcial. No se normaliza Unicode. Los IDs son únicos por árbol; referencias repetidas y ciclos se rechazan. `stable_block_id(document_id, locator)` ofrece un ID determinista independiente del orden de ejecución: el extractor debe aportar localizadores estables y distintos; el constructor también acepta IDs explícitos. El cambio de texto, estructura, orden o configuración requiere crear una nueva revisión; el almacenamiento y generación de IDs de revisión no forman parte de este lote. Un documento parcial puede contener texto disponible, pero no permite resolver evidencia.

Los localizadores son referencias sin espacios, `page` es entero positivo y `section` es texto opcional. La procedencia puede referirse a varias fuentes; el resolver actual deniega documentos con referencias a otra fuente porque aún no recibe sus permisos. No constituye una concesión de permisos ni de autoridad.

## Metadatos de estructura, procedencia y diagnóstico

La versión 1.1 agrega `Block.attributes`, `Provenance.page`, `section`, `bbox`, `bbox_space`, `extractor`, `extractor_version` y `attributes`, y `Diagnostic.severity`, `stage`, `locator` y `details`. La severidad es `Severity.INFO`, `WARNING`, `ERROR` o `FATAL`; los valores por defecto de los diagnósticos antiguos son `INFO` y `unknown`. Los atributos y detalles son objetos JSON copiados de forma inmutable, con claves de texto, números finitos y valores JSON anidados. Se preservan sin normalización ni interpretación de autoridad o permisos.

Una `bbox` es `(x_min, y_min, x_max, y_max)`, con cuatro números finitos y extremos ordenados. Exige `bbox_space`, token que identifica explícitamente sistema, origen y unidad, por ejemplo `pdf-points-top-left`; Mason no convierte ni valida la semántica específica de ese sistema. La página empieza en 1. La versión del extractor requiere nombre; ambos son opcionales y se registran por procedencia, independientemente de la revisión. Las demás convenciones de coordenadas y vocabularios específicos de atributos quedan para extractores futuros: asignarlos ahora supondría inferir detalles de formatos aún no implementados.

La revisión y el objeto raíz deben declarar `ir_schema_version` 1.1 para usar campos ampliados. El lector actual sigue aceptando 1.0 y reproduce sus bytes sin cambios, y rechaza extensiones incluso vacías bajo ese número. Los lectores antiguos rechazarán 1.1 en lugar de omitir metadatos. Los campos predeterminados de 1.1 se omiten en el JSON canónico; el hash del snapshot cubre los metadatos presentes, mientras que el digest textual no cambia por ellos. Un cambio de snapshot debe recibir una revisión nueva conforme a la política de identidad y persistencia del consumidor. No se migran snapshots ya existentes.

## Hashes y snapshots

El hash de bytes originales sigue en `source_sha256`. Para nuevas revisiones multibloque el `derived_sha256` es SHA-256 del JSON canónico `{"algorithm":"mason-leaves-1","leaves":[{"block_id":...,"text":...},...]}`; incluye todas las hojas en orden, también las hojas sin texto con `null`. La estructura y procedencia completas están protegidas por otro hash, `snapshot_sha256`, calculado sobre el objeto `document` completo, sin incluir el propio hash. `Document.snapshot()` devuelve el sobre JSON canónico; `Document.from_snapshot()` verifica el hash, campos exactos y versión antes de construir el árbol. El digest no es una firma ni sustituye almacenamiento confiable o control de acceso. Los snapshots no contienen fechas volátiles añadidas por el serializador.

El extractor histórico constitucional `utf8` usa SHA-256 de los bytes del texto íntegro, no `mason-leaves-1`. Este IR rechaza explícitamente revisiones con ese nombre para evitar reinterpretarlas. No cambia `ingest_text`, sus IDs, sus spans ni su hash. La integración futura debe conservar los snapshots antiguos y elegir el verificador según la versión del contrato; no reanclar evidencia automáticamente.

## Evidencia y permisos

`resolve_span(project_id, source, document, span, purpose)` verifica permiso explícito por finalidad, estado de fuente, proyecto, identidad y hashes de fuente/revisión, documento completo, hoja, offsets de puntos de código Unicode `[inicio, fin)`, hash y texto exactos del extracto y localizadores suministrados. Una revisión distinta falla; no se busca una revisión alternativa. La función recibe el registro y snapshot concretos de un llamador confiable: no consulta historial de revocaciones, no proporciona almacenamiento ni controla carreras de permisos. El consumidor debe imponer esas garantías y verificar el snapshot al recuperarlo. La resolución multifuente queda denegada hasta disponer de un contrato que compruebe todos los permisos. Constitution aplica además su propia política sobre historial de permisos y CAS. El adaptador `ManifestReader` de [CORPUS-26](views.md) implementa `DocumentReader` para una selección de revisiones independientes con consulta de acceso vigente. Un documento con procedencia de varios orígenes sigue bloqueado.

## Extractores

`ExtractorRegistry.register()` registra nombre único, versión y formatos; `extract()` requiere nombre y formato explícitos (`plaintext`, `markdown`, `html`, `xhtml`). Si falta la capacidad devuelve `EXTRACTOR_UNAVAILABLE`; si el extractor registrado declara indisponible su dependencia devuelve `DEPENDENCY_MISSING`. `FakeExtractor` devuelve un resultado configurado para pruebas. El puerto no descarga dependencias, no ejecuta OCR y no asigna permisos. Las futuras implementaciones deben verificar procedencia, aislamiento y errores específicos del formato.

El lote 03 podrá añadir fuentes y persistencia usando este contrato. Siguen abiertos el backend, retención y revocación, transacciones entre registros, políticas de acceso multifuente y la migración versionada de snapshots. El paquete solo importa biblioteca estándar y contratos ligeros; no cambia dependencias globales.

Ejemplo de snapshot a partir de un documento ya construido y de una revisión compartida cuyo digest se calculó con `derived_digest(blocks)`:

```python
raw = document.snapshot()
restored = Document.from_snapshot(raw)
assert restored.revision == document.revision
```

La verificación del snapshot detecta alteraciones accidentales; para detectar una sustitución deliberada, el consumidor debe comparar su digest con una referencia protegida fuera del sobre.
