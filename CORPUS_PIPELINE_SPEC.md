# MASON — Especificación técnica del subsistema de curaduría documental y corpus

**Estado:** especificación técnica v1.1 — 22 de diciembre de 2026  
**Repositorio:** [Robegr42/mason](https://github.com/Robegr42/mason)  
**Proyecto:** Model Adaptation & Synthetic Optimization eNgine (MASON)  
**Subsistema:** Data Curation / Corpus Pipeline  
**Documento complementario:** `MASON_CONSTITUTIONAL_AI_SPEC.md`  
**Alcance:** extracción documental auténtica, normalización, calidad, preparación de fuentes y corpus para modelos pequeños (SLM), generales o especializados.  
**Base tecnológica:** Python >=3.13, paquete `mason` de la distribución `mason-ai`, configuración YAML/API Python; licencia del fork MIT.

## 0. Contexto, alcance arquitectónico e integración con Mason

### 0.1 Estado comprobado del repositorio

Inspección de la rama `main` del fork el 22/12/2026, árbol `f16b2ad4f0bcd9265a2f38e09ce64a71070cedee` (no truncado):

| Evidencia | Estado observado / implicación |
|---|---|
| [README.md](https://github.com/Robegr42/mason/blob/main/README.md) | Visión de ingestión de conocimiento, generación sintética, HITL/TUI, adaptación PEFT, evaluación y exportación. Prevé YAML/Python, una Task API, `mason run pipeline.yaml [task]` y BeaverDB como almacenamiento/seguimiento. El propio README indica que muchas funcionalidades aún están en diseño. |
| [pyproject.toml](https://github.com/Robegr42/mason/blob/main/pyproject.toml) y [.python-version](https://github.com/Robegr42/mason/blob/main/.python-version) | Python >=3.13, Hatchling, paquete `mason`, CLI `mason = mason.cli:app`; dependencias declaradas: BeaverDB, lingo-ai, llama-cpp-python, PEFT, Rich, Transformers, Typer y Unsloth. Hay `uv.lock`. Aunque README presenta Unsloth como opcional, el pyproject inspeccionado lo declara directamente; la curaduría no lo necesita. |
| [mason/cli.py](https://github.com/Robegr42/mason/blob/main/mason/cli.py) | CLI Typer con `merge`, `chat`, `export`; no registra `run` ni API de curaduría. Importa módulos de modelos de forma temprana, por lo que conviene evitar que los servicios de datos dependan de la CLI. |
| [mason/chat.py](https://github.com/Robegr42/mason/blob/main/mason/chat.py), [merge.py](https://github.com/Robegr42/mason/blob/main/mason/merge.py), [convert.py](https://github.com/Robegr42/mason/blob/main/mason/convert.py) | Chat y fusión de adaptador LoRA; exportación GGUF aún sin implementar (`raise NotImplemented`). No son APIs de entrenamiento/ingestión que el subsistema pueda reutilizar actualmente. |
| [LICENSE](https://github.com/Robegr42/mason/blob/main/LICENSE) | MIT. Prioridad a dependencias permisivas y separación de extras con condiciones de licencia diferentes. |
| Árbol del repositorio | No contiene actualmente paquete de datos, Task API, harness constitucional, integración de BeaverDB ni directorio de pruebas visible. Los contratos y rutas propuestos en esta especificación son funcionalidades por construir, no APIs existentes. |

La revisión fue de lectura; no se ejecutaron instalaciones, entrenamiento, tests del repositorio ni benchmarks. No se modifica el fork mediante este documento. La arquitectura propuesta conserva compatibilidad con la evolución de Mason y con la especificación constitucional.

### 0.2 Responsabilidades entre subsistemas

- **Data Curation (este documento):** ingestión y extracción sin OCR, DocumentIR, limpieza conservadora, control de calidad, registro revisionado de fuentes, preparación declarativa de vistas autorizadas, deduplicación, descontaminación y exportación de corpus. No llama a un modelo generativo ni interpreta autoridad normativa.
- **Constitutional Engineering:** selección y registro de fuentes, evidencias con anclajes exactos, normas candidatas, deliberación, revisión, releases constitucionales y evaluación; consume DocumentIR y metadatos, no reimplementa extracción. La autoridad normativa y la ratificación son responsabilidad del harness.
- **Synthetic Data:** a partir del conocimiento curado y, cuando aplique, una release constitucional aprobada, genera instrucciones, preguntas/respuestas, preferencias y demás ejemplos; registra linaje de fuentes, particiones y versión de constitución. No forma parte de la extracción ni se mezcla automáticamente con el corpus documental.
- **Training & Adaptation:** consume explícitamente artefactos de corpus para preentrenamiento o continued pretraining, o datasets estructurados producidos por SFT/DPO y otros métodos de postentrenamiento; prepara tokenización, packing, optimización y evaluación. El framework puede soportar modelos generales y de dominio sin obligar a todos a personalizarse mediante PEFT o datos sintéticos.
- **Evaluation, Tracking & Export:** contratos compartidos de artefactos, ejecución, métricas y evaluación; exportación de modelos y adaptadores queda fuera del pipeline documental.

La integridad documental precede a la selección de un corpus de entrenamiento. Una fuente puede ser valiosa para análisis constitucional sin estar autorizada o ser adecuada para entrenamiento; una fuente de conocimiento no adquiere autoridad normativa por haber superado controles de extracción. La calidad textual, los permisos por finalidad y la autoridad son dimensiones independientes.

### 0.3 Restricciones de diseño

**Prohibición absoluta de OCR:** el subsistema no ejecutará OCR, reconocimiento visual de texto ni recuperación generativa de caracteres bajo ninguna circunstancia, ni instalará ni activará backends dedicados a esa función. No hay modo de fallback OCR ni opción que lo habilite. Solo se extrae texto y estructura respaldados por información textual o mapas de caracteres del archivo fuente. Si la información no es recuperable, se registra el diagnóstico y se descarta o pone en cuarentena. Leer una capa textual que ya existe en un documento no equivale a ejecutar OCR.

La interfaz de curaduría es Python local e independiente de los módulos pesados de entrenamiento/inferencia. Se integra como paquete interno de `mason`, emplea configuración YAML alineada con la filosofía del README, utiliza adaptadores de seguimiento/persistencia compatibles con la futura Task API y permite ejecutar etapas sin cargar modelos ni descargar pesos. Los cambios de empaquetado general del fork (por ejemplo, mover dependencias pesadas existentes a extras de entrenamiento) son una decisión transversal, no una modificación implícita de este subsistema.

## 1. Objetivos y alcance

Ingestar documentos heterogéneos, extraer texto auténtico y estructura recuperable, corregir artefactos de extracción, medir calidad, filtrar, deduplicar y generar corpus reproducibles preparados para múltiples consumidores de Mason: fuentes citables para Constitutional Engineering, conocimiento para generación sintética, y corpus para tokenización y entrenamiento directo. Soporte de corpus generales, de dominio e híbridos, sin imponer un único tipo de tarea o modelo.

### 1.1 Requisitos funcionales

- RF-01: detectar formatos por contenido y estructura, no solo por extensión; validar integridad y permisos de acceso.
- RF-02: admitir inicialmente TXT, Markdown, HTML/XHTML, EPUB, DOCX y PDF; añadir ODT, XML, RTF y otros formatos mediante plugins.
- RF-03: utilizar extractores alternativos y recuperación especializada cuando falle la extracción primaria, sin OCR.
- RF-04: representar texto, orden, estructura, procedencia y diagnósticos en un modelo común; permitir recuperación parcial solo mediante política explícita.
- RF-05: corregir codificaciones, caracteres, saltos, segmentación y ruido documental sin reescribir el contenido semántico.
- RF-06: evaluar calidad de extracción y calidad de contenido de manera separada, a nivel documental y de bloque/página cuando corresponda.
- RF-07: generar corpus deduplicado, filtrado según perfil, con identificación de idioma opcional, tratamiento de datos sensibles y descontaminación de evaluación.
- RF-08: exportar JSONL (texto plano o Markdown), TXT y Markdown; Parquet opcional. Conservar metadatos fuera del campo textual que consume el modelo.
- RF-09: ofrecer APIs componibles, configuración declarativa y CLI; ejecutar etapas de manera independiente o en cadena.
- RF-10: emitir inventario, métricas, diagnósticos, causas de descarte e información suficiente para reproducir e inspeccionar cada ejecución.
- RF-11: mantener un registro documental revisionado con DocumentIR íntegro, hashes, anclajes por bloque, permisos por finalidad y vínculos a originales/duplicados, independiente de las vistas de entrenamiento.
- RF-12: materializar explícitamente vistas de fuentes constitucionales, base de conocimiento y corpus de entrenamiento sin transferir por defecto el contenido entre finalidades.
- RF-13: entregar manifests versionados y referencias trazables para que SFT/preferencias/ejemplos sintéticos hereden grupos y restricciones de splits; evitar filtraciones de evaluación y autorización implícita de transmisión externa.
- RF-14: usar una API Python tipada y YAML de Mason, con integración en su Task API y seguimiento cuando estén disponibles, sin segunda raíz CLI ni runtime de ML requerido para datos.

### 1.2 Requisitos no funcionales

- Procesamiento local en CPU, sin red por defecto, consumo de memoria limitado, escritura incremental, backpressure y concurrencia acotada.
- Herramientas abiertas y preferiblemente de licencia permisiva; evitar dependencias pesadas obligatorias, infraestructura distribuida, bases de datos vectoriales y runtimes adicionales en el núcleo.
- Diseño modular, inyección de adaptadores, determinismo, versiones de configuración, pruebas automatizadas y fallos explícitos.
- Aislar parsers complejos de documentos no confiables; no ejecutar contenido incrustado.
- Preservar originales; jamás sobrescribir un archivo fuente durante reparaciones.

### 1.3 Fuera de alcance inicial

OCR de cualquier tipo, extracción visual de imágenes, interpretación de fórmulas a partir de imágenes, reconstrucción generativa o traducción, evasión de DRM o contraseñas, entrenamiento del modelo y tokenización definitiva, revisión jurídica automatizada de permisos, razonamiento semántico profundo y deduplicación por embeddings; extracción de principios constitucionales, ratificación de constituciones, generación sintética, SFT/DPO/RLAIF, embeddings/RAG e inferencia. No asumir que todo contenido digital es recuperable. Una capa textual preexistente, incluso producida anteriormente por OCR, puede leerse si supera controles y la política lo admite; nunca se ejecutará OCR en este sistema.

## 2. Arquitectura y flujos

```mermaid
flowchart TD
    A[Inventario e ingestión segura] --> B[Detección de formato y validación]
    B --> C{Adaptador de formato sin OCR}
    C --> P[PDF: diagnóstico, extracción, fallback]
    C --> W[DOCX / ODT]
    C --> E[EPUB / HTML]
    C --> T[TXT / Markdown / otros]
    P --> I[DocumentIR]
    W --> I
    E --> I
    T --> I
    I --> N[Reconstrucción y limpieza conservadora]
    N --> Q[Validación de extracción]
    Q -->|Reintento limitado| C
    Q -->|Fallido o incierto| X[Cuarentena / descarte]
    Q -->|Aceptable| S[Registro documental revisionado / DocumentIR]
    S --> V{Selección explícita por finalidad y permiso}
    V --> K[Vista de conocimiento]
    V --> H[Vista de fuentes constitucionales]
    V --> F[Curaduría para entrenamiento]
    F --> D[Deduplicación y descontaminación]
    D --> U[División por grupos cuando se solicita]
    U --> O[Corpus JSONL / TXT / MD / Parquet]
    K --> KD[Generación sintética y linaje]
    H --> CAI[Constitutional Engineering]
    O --> TR[Training / Adaptation]
    CAI -->|Release aprobada| KD
    KD -->|Dataset válido y segregado| TR
    F --> X
    D --> X
    S --> R[Manifiestos y seguimiento de Mason]
    K --> R
    H --> R
    O --> R
    X --> R
```

Cinco pipelines reutilizables: `extraction`, `cleaning`, `quality`, `curation`, `export`. Los controles rápidos de extracción también operan dentro del fallback PDF; la validación global no crea ciclos infinitos. Toda etapa devuelve un resultado tipado y diagnósticos, no solo cadenas. La calidad de extracción, la elección por finalidad, filtrado de entrenamiento, deduplicación y división son decisiones separadas. El registro documental no desaparece cuando se excluye un documento de un corpus de entrenamiento; los permisos y la retención determinan qué información se conserva y quién puede acceder a ella. El contenido sintético y normativo es producido por otros subsistemas y no retroalimenta automáticamente el registro fuente.

### 2.1 Estructura de referencia

```text
mason/data/
  core/           document.py, block.py, diagnostics.py, interfaces.py, registry.py
  ingestion/      scanner.py, detection.py, validation.py, security.py
  extractors/
    pdf/          extractor.py, fallback.py, fonts.py, cmap.py, layout.py, repair.py
    docx.py       epub.py       html.py       markdown.py
    plaintext.py  odt.py        rtf.py        ...
  normalization/  unicode.py, encoding.py, whitespace.py, paragraphs.py,
                  dehyphenation.py, boilerplate.py
  quality/        metrics.py, scoring.py, language.py, validation.py
  curation/       filters.py, deduplication.py, privacy.py, decontamination.py, splitting.py
  sources/        repository.py, revisions.py, evidence.py, permissions.py
  views/          knowledge.py, constitutional_sources.py, training.py, selection.py
  exporters/      txt.py, markdown.py, jsonl.py, parquet.py
  pipelines/      extraction.py, cleaning.py, curation.py, executor.py
  profiles/       configuración de perfiles
  reports/        manifests, summaries, diagnóstico
  tasks.py        adaptadores para Task API futura
  config.py       configuración y validación
tests/data/       unit/, integration/, fixtures/, golden/, security/, benchmarks/
```

Ruta y nombres propuestos dentro de `mason`, no módulos ya existentes. La API `mason.data` y sus submódulos no dependen de `mason.chat`, `mason.merge`, `mason.convert`, de la CLI Typer ni de runtimes de entrenamiento. Registro de adaptadores por tipo MIME o formato detectado, capacidades declaradas y dependencias opcionales; errores `DEPENDENCY_MISSING` cuando no se ha instalado un extra. Evitar importar motores opcionales al importar el paquete base. Usar importaciones diferidas para integrar tareas de datos con la CLI compartida cuando se desarrolle `mason run`. La separación de dependencias del paquete completo requiere revisar `pyproject.toml` y `uv.lock` en una decisión de empaquetado común; una implementación ligera del subsistema no garantiza por sí sola una instalación ligera de todo Mason.

### 2.2 Vistas documentales y corpus por finalidad

| Artefacto/vista | Consumidor | Política de contenido |
|---|---|---|
| `document_ir` + registro de fuentes | Data Curation y adaptadores de otros subsistemas | Revisión inmutable del texto estructurado y diagnóstico; conserva procedencia aunque existan duplicados, sin dar permiso de uso por defecto. |
| `knowledge` | Synthetic Data, recuperación de contexto local | Fragmentos/segmentos autorizados con referencias a bloques completos, contexto y grupo de fuga. No genera instrucciones ni impone vector store; el consumidor decide indexación/chunking. |
| `constitutional_sources` | Constitutional Engineering | Selección explícita de fuentes normativas, de inspiración, evidencia, conocimiento o feedback; mantiene definiciones, negaciones, excepciones, tablas y referencias. No asigna autoridad ni elimina versiones normativas por similitud. |
| `training_corpus` | Training & Adaptation | Registros textuales autorizados para preentrenamiento/continued pretraining; reglas de perfil, deduplicación, descontaminación de evaluación y splitting específico del experimento. |
| `quarantine` / diagnóstico | Auditoría y revisión | Estado, motivos, procedencia y artefactos parciales únicamente según retención/privacidad. No es fuente automática de entrenamiento ni normativa. |

Una fuente marcada para varios usos genera vistas separadas referenciando la misma revisión, no copias opacas sin linaje. Una vista de conocimiento general no equivale a un dataset de instrucciones; los outputs SFT, DPO y otros ejemplos producidos por Mason tendrán su propio schema y manifiesto. Los perfiles de curaduría no se confunden con las finalidades: por ejemplo, una fuente jurídica puede ser procesada en perfil `legal` tanto para una base de conocimiento como para CAI, bajo permisos distintos. Una nueva transformación produce un derivado versionado, no altera el texto referenciado por otras versiones.

## 3. Modelo documental intermedio (DocumentIR)

No perder estructura en la frontera del extractor. Las siguientes interfaces son contratos orientativos, no clases finales; usar `dataclasses` y anotaciones de tipo o las abstracciones equivalentes ya existentes.

```python
from dataclasses import dataclass, field
from typing import Any, Literal

@dataclass
class Provenance:
    source_id: str
    page: int | None = None     # base 1, si aplica
    section: str | None = None
    locator: str | None = None  # ruta interna, xpath, rango de bytes, etc.
    bbox: tuple[float, float, float, float] | None = None
    extractor: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

@dataclass
class Block:
    id: str
    kind: str
    text: str
    children: list['Block'] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)
    provenance: list[Provenance] = field(default_factory=list)

@dataclass
class Diagnostic:
    code: str
    severity: Literal['info', 'warning', 'error', 'fatal']
    stage: str
    message: str
    locator: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

@dataclass
class Document:
    id: str
    source: str
    source_format: str
    source_sha256: str
    blocks: list[Block]
    metadata: dict[str, Any] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
```

El contrato núcleo `Document`/`Block` coincide con el definido como entrada del harness en `MASON_CONSTITUTIONAL_AI_SPEC.md` (§4). Para interoperabilidad, la revisión y el hash del derivado se almacenan en una entidad de registro separada o como metadata tipada en el IR, no mediante otra jerarquía documental incompatible.

### 3.1 Invariantes y estructura

- UTF-8 Unicode válido en la serialización; NFC en prosa después de normalizar; preservar carácter original cuando su transformación sea incierta.
- IDs de fuente y documento estables según política documentada; huella de bytes del archivo distinta de la huella del contenido normalizado. Distinguir identidad documental de identidad de un derivado. IDs de bloques reproducibles; no usar orden aleatorio de workers.
- Bloques ordenados según lectura, conservando encabezados, párrafos, listas y elementos, tablas y filas/celdas, código, ecuaciones, citas, notas, pies de figura, cabecera/pie, separadores y `unknown`. El contrato debe evitar duplicación entre `text` de un bloque padre y sus hijos: usar hijos como contenido o texto atómico, no ambos al exportar.
- Atributos opcionales: nivel de título, orientación, idioma, estilo, visibilidad, confianza/evidencia de recuperación, tipo de ecuación, encabezados de tabla, rowspan/colspan, enlace de referencia, asociación etiqueta-nota, fuente PDF y orden original. Definir sistema de coordenadas y unidad para bbox; no mezclar orígenes sin conversión.
- Proveniencia de bloques y transformaciones: número de página o recurso interno, localizador de origen, extractor/versiones, reparación y evidencia. Si se combinan bloques, conservar procedencias múltiples.
- Versionar el esquema del IR y del corpus. No depender de objetos específicos de un motor dentro del IR.
- El texto normativo evidenciado pertenece a una revisión concreta e inmutable. Las transformaciones que cambien texto de bloque, orden, segmentación o permisos relevantes producen nuevas revisiones con relación `derived_from` / `supersedes`; no modificar offsets de una revisión antigua. Los cambios de autorización se registran mediante eventos y pueden invalidar el uso posterior sin reescribir el historial.
- Los bloques `unknown` o incompletos deben quedar señalados, nunca etiquetados como correctos sin evidencia.
- Los metadatos incluyen título, autor, fecha, origen/URI sanitizada, licencia declarada y estado de autorización conocidos, idioma(s), cobertura, hashes y perfil. Los valores desconocidos son `null`/estado `unknown`, no conjeturas.

### 3.2 Interfaces públicas mínimas

```python
class Extractor(Protocol):
    def supports(self, detected_format: str) -> bool: ...
    def extract(self, source: Source, context: ExtractionContext) -> ExtractionResult: ...

class DocumentTransform(Protocol):
    def apply(self, document: Document, context: PipelineContext) -> TransformResult: ...

class QualityEvaluator(Protocol):
    def evaluate(self, document: Document, context: PipelineContext) -> QualityReport: ...

class CorpusStage(Protocol):
    def process(self, documents: Iterable[Document], context: PipelineContext) -> Iterable[Document]: ...

class Exporter(Protocol):
    def write(self, documents: Iterable[Document], destination: Path) -> ExportReport: ...
```

Implementar tipos concretos según repo (`Source`, `ExtractionResult`, `TransformResult`, contextos, reportes y políticas). Contrato de `ExtractionResult`: documento parcial o completo, estado, páginas esperadas/inspeccionadas/extraídas/sin texto/no recuperables, motor y diagnósticos. Los adaptadores externos no deberían recibir un path arbitrario donde escribir. Contexto con límites, configuración inmutable, logging estructurado y cancelación. Resultado de cada transformación incluye estadísticas antes/después, advertencias y trazabilidad suficiente; no debe duplicar el documento entero en memoria si no hace falta. Reglas idempotentes cuando corresponda; testear que reaplicar una normalización no produce cambios adicionales inesperados.

### 3.3 Registro de fuentes y contrato de evidencia para Constitutional AI

Esta frontera hace que `DocumentIR` sea reutilizable y no meramente una estructura transitoria. Se conservan snapshots canónicos de las revisiones de IR autorizadas para consumo documental. El almacenamiento del contenido puede ser protegido o sujeto a política de retención; no se permite que un anclaje se resuelva silenciosamente contra texto nuevo o eliminado. Duplicados pueden compartir un derivado exacto, pero cada origen conserva identidad, versión, permisos y contexto propios. No fusionar fuentes normativas o ediciones por MinHash sin revisión del consumidor.

| Entidad/contrato | Campos e invariantes mínimos |
|---|---|
| `SourceRecord` (datos comunes) | `project_id`, `source_id` estable, `source_revision`, `document_id`, tipo/formato, título, autor/entidad, fecha si existe, URI sanitizada, SHA-256 original, licencia/permiso y política por finalidad, idioma y estado. El harness añade autoridad, vigencia, ámbito y decisiones normativas; Data Curation no las asigna. |
| `DocumentRevision` | `document_id`, `revision_id`, `source_id`, `source_revision`, `schema_version`, `source_sha256`, `derived_sha256` calculado sobre serialización canónica documentada del IR (sin campos volátiles), hash de configuración, run_id, extractor/versiones, rel. a revisión anterior y referencia de almacenamiento. |
| `EvidenceSpan` (referencia común) | `source_id`, `source_revision`, `document_id`, `revision_id`, `derived_sha256`, `block_id`, `offset_start`, `offset_end`, `excerpt_sha256`, `page/section/locator` si existe, cobertura. Los offsets son índices de puntos de código Unicode del texto exacto del bloque normalizado, base 0, fin exclusivo; nunca bytes UTF-8 ni índices del Markdown serializado. El excerpt es exacto y accesible según política. |
| `SourcePermission` | Finalidad (`knowledge`, `constitutional_sources`, `training`, `evaluation`), estado (`allowed`, `denied`, `review_required`, `unknown`), alcance/fecha/fuente de la decisión; `allow_remote_processing` independiente y `false` por defecto. Permiso desconocido no es autorización. |
| `ArtifactManifest` | artifact_id, artifact_type, schema_version, project_id, run_id, input_refs exactas (revisión/hash), política/config digest, archivos relativos y hashes, counts, restricciones de uso/partición y versiones de software. Compatible conceptualmente con el manifiesto constitucional. |

API de referencia: `get_document_revision(source_id, source_revision, revision_id)`, `list_blocks(revision_ref)`, `resolve_span(revision_ref, block_id, start, end)`, `verify_span(span)`, `get_context(span, policy)` y `select_sources(view_spec, context)`. Son contratos propuestos, no métodos presentes en el fork. Verificar hash y límites de offsets antes de entregar evidencia; el texto representado por un bloque padre o serialización de vista no sustituye al texto exacto del bloque hoja. No contar dos veces parent/children. Un bloque sin texto recuperable no produce evidencia. Si el documento cambia, se invalidan caches y relaciones derivadas de la revisión nueva; las referencias antiguas siguen resolviendo exactamente si la retención y permisos lo permiten, o informan `SOURCE_REVISION_UNAVAILABLE`/`SOURCE_ACCESS_DENIED` sin aproximación silenciosa. El consumidor constitucional es responsable de revalidar las normas afectadas.

La vista constitucional consume documentos completos o selecciones rastreables antes de filtros de corpus que puedan eliminar notas, definiciones, cláusulas, negaciones o versiones. Los filtros conservadores de extracción y privacidad siguen aplicando; no se entrega contenido parcial crítico, fuente de procedencia incierta o no autorizada de forma automática. El objeto `SourceRecord` del harness, descrito en §4.2 de su especificación, puede extender/adaptar el registro documental sin duplicar identificadores ni parsers. Los metadatos de autoridad los añade exclusivamente el harness.

## 4. Ingestión y seguridad

1. Enumerar archivos de entrada según política de inclusión/exclusión, sin seguir enlaces simbólicos fuera de la raíz autorizada; no recorrer outputs y temporales del propio proceso.
2. Calcular SHA-256 por streaming. Detectar duplicados binarios tempranamente; conservar el inventario de todas las procedencias.
3. Detectar formato con firmas y validación estructural (PDF, ZIP/OOXML/EPUB/ODT, texto, XML). No confiar solo en ZIP ni en extensión; tratar formatos desconocidos como no soportados. `zipfile`, `struct`, `mimetypes` como ayudas; adaptador opcional a libmagic si se justifica.
4. Verificar límites de archivo, recursos descomprimidos, profundidad de contenedores, cantidad de entradas/páginas, tiempo, memoria, salida y concurrencia. Validar los límites también mientras se descomprime/procesa (no confiar solo en cabeceras). No cargar un PDF gigantesco completo inadvertidamente.
5. Identificar archivos cifrados, dañados o con DRM; únicamente credenciales explícitas autorizadas, nunca eludir DRM. No registrar contraseñas.
6. Procesar documentos complejos en workers aislados: directorio temporal propio, privilegios mínimos, sin red, sin macros/JS, sin ejecución de adjuntos u objetos, sin resolución automática de URLs. Una separación de procesos por sí sola no garantiza aislamiento de seguridad; aplicar las restricciones disponibles en cada plataforma y reportar si no se pueden imponer.
7. Para ZIP, rechazar rutas absolutas, traversal, symlinks peligrosos, bombas de descompresión y desbordamientos de cuotas. Preferir leer entradas directamente sin extraer a disco. En XML desactivar DTD externas, entidades externas y acceso a red; controlar profundidad/tamaño. En HTML no ejecutar JS ni interpretar remotos.
8. Usar subprocess sin `shell=True` para herramientas externas, argumentos validados, timeout, límite de salida y limpieza. Terminar el grupo de procesos al exceder límites cuando esté disponible.
9. Registrar causas de rechazo en manifiesto, no detener toda la ejecución por un archivo defectuoso. Excepciones inesperadas del framework sí deben distinguirse de errores de datos.

Estados: `ACCEPTED`, `ACCEPTED_WITH_WARNINGS`, `PARTIAL`, `QUARANTINED`, `REJECTED`, `FAILED`, `DUPLICATE`. `PARTIAL` describe cobertura, no autorización automática para entrenar; aceptación parcial requiere `allow_partial_documents=true`, cobertura documentada y política de mínimos. Páginas legítimamente blancas no cuentan como pérdida si se identifican suficientemente. Una página exclusivamente gráfica puede ser irrelevante o contener texto visual irrecuperable; señalar incertidumbre, no inventar cobertura. Por defecto, ante pérdida material conocida o incertidumbre alta, cuarentena.

## 5. Extractores independientes y tecnologías candidatas

| Formato | Principal | Complemento o alternativa | Consideraciones |
|---|---|---|---|
| PDF | pypdf | pypdfium2, pdfminer.six, fonttools | Fallback por calidad; recuperación CID y geometría |
| DOCX | python-docx | lxml y OOXML directo | Orden de bloques, revisiones, notas, tablas |
| DOC legado | antiword | LibreOffice headless opcional | Dependencia externa; aislar conversión |
| EPUB | zipfile + lxml | ebooklib opcional | OPF, manifest, spine, XHTML, DRM |
| HTML/XHTML | lxml | trafilatura para web | No aplicar filtro web a todo HTML |
| Markdown | markdown-it-py | mistune | AST, extensiones, tablas, código |
| TXT | Python estándar | charset-normalizer, ftfy | Decodificación estricta, diagnóstico |
| ODT | zipfile + lxml | odfpy | XML estructurado, listas, tablas |
| RTF | striprtf | Pandoc opcional | Codificación, grupos, objetos; pérdida declarada |
| LaTeX | pylatexenc | Pandoc opcional | Conservar fórmulas, no ejecutar TeX |
| XML / FB2 | lxml | ElementTree | Esquemas y perfiles; seguridad XML |
| JSON / JSONL | json | ijson opcional | Selección explícita de campos textuales, streaming |
| CSV / TSV | csv | Polars opcional | Esquema, encabezados y serialización de filas |
| PPTX | python-pptx | OOXML directo | Orden de diapositivas, notas; geometría incierta |
| MOBI / AZW sin DRM | adaptador opcional | Calibre | Coste de dependencias; no eludir DRM |

No instalar toda la tabla; prioridad inicial en formatos principales. Extras propuestos para `mason-ai`: `pdf`, `pdf-repair`, `office`, `ebooks`, `web`, `language`, `dedup`, `parquet`, `legacy`, sujetos a compatibilidad Python 3.13 y empaquetado real; no existen aún en el pyproject revisado. Python estándar (`hashlib`, `json`, `gzip`, `sqlite3`, `unicodedata`, `concurrent.futures`) para núcleo; parser YAML seguro de referencia (PyYAML SafeLoader o mecanismo compartido de Mason, sin tags arbitrarios). Licencias verificadas por versión antes de empaquetar; el fork usa MIT. `pdfminer.six` usa MIT, `pypdfium2` declara Apache-2.0/BSD-3-Clause y PDFium licencias BSD-style y transitivas; PyMuPDF, aunque útil, tiene licenciamiento AGPL/comercial y no será obligatorio. Poppler/pdftotext y Apache PDFBox (Java) como backends diagnósticos opcionales. No afirmar que un motor gana en precisión o memoria sin medirlo.

## 6. Pipeline PDF sin OCR (prioridad técnica)

### 6.1 Inspección y clasificación

Clasificar de forma preliminar: PDF digital con texto válido, imagen-only, escaneado con capa textual existente, mixto, fuentes personalizadas, texto transformado en trazados vectoriales, cifrado, estructuralmente dañado. En los casos gráficos sin capa textual, devolver `PDF_NO_TEXT_LAYER` o diagnóstico más específico y descartar/cuarentena; no renderizar para reconocer glifos. En un PDF con capa existente, evaluar legibilidad y superposición; no confundir texto invisible legítimo con ruido. Inspeccionar páginas rotadas, etiquetas estructurales, fuentes y recursos, streams, cifrado y tamaño; nunca inferir estructura solamente del número de caracteres.

### 6.2 Estrategia de backends

- Backend inicial de referencia: `pypdf`, con extracción de texto y layout cuando proceda.
- Alternativos: `pypdfium2` (implementación PDFium) y `pdfminer.six` (posiciones, fuentes, layout). Orden configurable, no rígido; seleccionar candidato por características del PDF y benchmarks. Poppler/pdftotext, PyMuPDF y PDFBox opcionales. `pdfplumber` para geometría, tablas y diagnóstico si aporta valor.
- No ejecutar todos los motores en todos los archivos. Evaluar salida del primer motor, y solo si hay fallos, vacíos, CID, divergencia estructural o puntuación dudosa, reintentar en página(s) o documento completo. Muestrear comparación entre motores en evaluación de calidad y benchmarks.
- Ante fallo de estructura, intentar `qpdf` o `pikepdf` sobre copia temporal, si está instalado y permitido. Reparar estructura no garantiza corregir mapas Unicode. Registrar diferencias y repetir validación. Limitar número de intentos/tiempo global.
- Seleccionar un candidato por página, sección o documento con evidencia y consistencia, no por longitud máxima. Comparar cobertura, U+FFFD, PUA, CID, coherencia de palabras, lectura y discrepancias. No construir texto uniendo arbitrariamente fragmentos de varios motores. Si candidatos discrepan significativamente y no hay evidencia suficiente, cuarentena.
- Reportar cada intento: motor/versión, modo, páginas, duración, tamaño, métricas, fallos y seleccionado. Mantener trazabilidad del candidato concreto por bloque.

### 6.3 Resolución CID, CMap y fuentes (PDFCharacterResolver)

CID no equivale a Unicode y las fuentes CID no son por sí mismas un error. El código de carácter en un stream puede tener longitud variable y requiere CMap. Rutas posibles:

```text
Código original (bytes) -- ToUnicode válido ------------------------> Unicode
Código original (bytes) -- Encoding CMap --> CID -- CIDToGIDMap --> GID
                                                     (según fuente)
GID / nombre de glifo -- mapa Unicode de fuente inequívoco ---------> Unicode
```

En fuentes simples existen también codificaciones estándar y `/Differences`; en CIDFontType0/CFF no asumir que se aplica el mismo esquema GID que en Type2/TrueType. `Identity-H`/`Identity-V` indica un tipo de codificación, no que el CID sea Unicode. Un glifo puede corresponder a varios caracteres (ligadura, secuencia, alternativas); el mapeo inverso puede ser ambiguo. Las fuentes subset con nombres iguales pueden tener mappings distintos: cachear por identidad de recurso/font fingerprint y mapa aplicable, no solo por nombre.

Diagnóstico y tratamiento por caso:

| Caso | Acción |
|---|---|
| ToUnicode válido pero mal interpretado | Backend alternativo; respetar CMap de códigos originales a Unicode, longitudes y secuencias |
| ToUnicode parcial | Completar solo correspondencias respaldadas por evidencia disponible |
| ToUnicode ausente | Inspeccionar Encoding, CMaps predefinidos/incrustados, colección CID, CIDToGIDMap cuando aplique, fuentes embebidas, glyph names, cmap y ActualText |
| ToUnicode inconsistente / texto aparentemente válido pero incorrecto | Detectar anomalías y contrastar motores, fuentes y evidencia textual; no adivinar un cifrado de sustitución |
| Fuente subset sin mapas, nombres genéricos, dibujo sin datos suficientes | Irrecuperable sin reconocimiento visual: rechazar bloque/documento según política |

Pasos del resolver:

1. Detectar CID no resueltos (p. ej. `(cid:123)`), U+FFFD, PUA, controles, secuencias inesperadas, ausencia de mapas y texto lingüísticamente anómalo. Un patrón CID podría ser literal en documentación técnica: usar procedencia y contexto del extractor. PUA y símbolos no siempre son errores.
2. Inspeccionar diccionario `/Font`, `/Subtype`, `/Encoding`, `/ToUnicode`, `/DescendantFonts`, `/CIDSystemInfo`, `/CIDToGIDMap`, `/FontDescriptor`, `/FontFile`, `/FontFile2`, `/FontFile3` y `/ActualText` de contenido marcado cuando sea relevante. Resolver CMaps/streams con límites y sin acceso remoto; respetar `codespacerange`, `bfchar`, `bfrange`, `usecmap` y secuencias Unicode válidas.
3. `fonttools.ttLib.TTFont`, CFF o herramientas específicas para inspección de fuentes embebidas. Invertir cmap solo cuando sea inequívoco y vinculado al código/CID/glifo concreto. Respetar ligaduras, colecciones y nombres/glyphlist estándar en caso de evidencia. No usar el índice CID como código Unicode por defecto.
4. Mantener mapeos por fuente/recurso, registrar código original, evidencia, nuevo Unicode, casos ambiguos/faltantes. Evitar reescribir el PDF original; aplicar recuperación en extracción/IR o en copia temporal si es necesario.
5. Reevaluar lectura, Unicode, páginas y coherencia. Si persisten caracteres irrecuperables o se desconoce contenido material, rechazar por defecto. No «arreglar» por frecuencia de palabras inventando caracteres; las estadísticas lingüísticas son señal, no prueba.

Pruebas: PDF con mapas válidos, parciales, ausentes, bytes de longitud variable, fuentes subset distintas, ActualText, ligaduras, CJK y escritura vertical, mapas estructuralmente incorrectos, Unicode plausible pero erróneo, fuente no reversible. Construir fixtures sintéticos con ground truth y documentos redistribuibles autorizados si son necesarios. No afirmar soporte universal. El MVP puede diagnosticar más casos de los que recupera; extender por familias verificadas.

### 6.4 Reconstrucción de layout y ruido

| Problema | Tratamiento |
|---|---|
| Columnas, cuadros, notas laterales | Orden semántico del PDF etiquetado cuando sea fiable; si no, agrupar líneas y bloques por coordenadas, espacios, columnas y orientación; si duda, marcar |
| Orden de páginas/orientación/bidi | Transformar coordenadas coherentes, rotación, respetar CJK vertical y escritura derecha-izquierda; no invertir todas las cadenas RTL indiscriminadamente |
| Palabras sin espacios o letras artificialmente separadas | Inferencia con distancia, tamaño de fuente y contexto; no concatenar símbolos matemáticos/código |
| Guiones finales y saltos artificiales | Distinguir guiones léxicos de corte de línea; reconstrucción conservadora por bloques; preservar si ambiguo |
| Repeticiones de cabeceras, pies, numeración | Frecuencia entre páginas, posición, variación de dígitos, estilo; descartar solo con evidencia, no todos los textos repetidos |
| Marcas de agua y superposición | Detectar geometría, rotación, frecuencia y capas duplicadas; distinguir texto visible y capa textual legítima |
| Ligaduras y símbolos especializados | Expansión selectiva sin perder semántica; conservar símbolos científicos |
| Tablas y celdas fusionadas | Reconstruir por geometría o tags; mantener filas y celdas, no entremezclar con cuerpo; si no fiable, bloque incierto |
| Fórmulas | Conservar fuente textual o marcado recuperable; devolver representación exacta cuando disponible; no inventar LaTeX ni convertir una imagen |
| Citas, notas y pies de figura | Asociar referencias con bloques cuando exista evidencia; mantener como bloques diferenciados |
| Texto cortado, cubierto o invisible | Evaluar procedencia, posible duplicación y visibilidad; no incorporar texto oculto incidental; detectabilidad limitada |
| Páginas no recuperables | Registrar todas; aceptación parcial según política |

La frecuencia de encabezados en un PDF corto puede ser insuficiente. El layout es heurístico; no garantizar lectura perfecta con todos los documentos.

## 7. Extracción de otros formatos

### 7.1 DOCX y Office

- Leer bloques de párrafo y tabla en su orden original; recorrer tablas anidadas, listas según numbering/styles, títulos, texto enriquecido, hipervínculos, notas al pie/final, figuras con captions y cuadros de texto recuperables. Utilizar `python-docx` y XML directo para elementos no expuestos. Distinguir secciones, cabeceras, pies y referencias.
- Política de revisiones: vista final por defecto (inserciones vigentes incluidas, eliminaciones excluidas); comentarios excluidos por defecto y separados si se solicitan. No mezclar versiones. Registrar elementos no soportados.
- Gestionar campos/índices, texto oculto, símbolos, tablas con celdas fusionadas, fórmulas OMML y objetos incrustados. Leer únicamente contenido textual auténtico; conservar OMML como representación estructurada cuando proceda o marcar ecuación no recuperada. No extraer texto de una imagen.
- DOC legado, RTF y formatos con convertidores: opcionales, sin macros, sin red, con sandbox y diagnóstico de pérdida. LibreOffice/Pandoc solo si se justifica; no incorporarlos al núcleo.

### 7.2 EPUB

Abrir contenedor ZIP validado, resolver `META-INF/container.xml`, OPF, manifest y `spine` del documento raíz. Recorrer las referencias del spine en su orden de lectura, no orden alfabético de archivos. Resolver rutas relativas dentro del contenedor y fragmentos de enlaces; prohibir saltos fuera y recursos remotos. Tratar `linear=no`, índices/nav, portadas, metadata editorial y notas según perfil, evitando duplicar capítulo o nota. Conservar capítulos, secciones, listas, tablas, XHTML y MathML. Registrar XHTML malformado, capítulos ausentes, fixed layout, contenido gráfico, imágenes y cifrado. No tratar toda entrada `encryption.xml` como DRM de texto sin mirar recursos afectados (p. ej. fuentes ofuscadas). No eludir DRM. Un EPUB de solo imágenes no es procesable.

### 7.3 HTML / XHTML

Dos perfiles: `structured_html` para libros/documentos exportados y `web_article` para páginas web. Parser `lxml` para DOM, entidades, texto de bloques, headings, enlaces, alt text explícito como metadato/caption según política, tablas/listas, code y MathML. HTML roto: parser tolerante y diagnóstico. Excluir scripts, estilos, navegación redundante, formularios, anuncios, cookies, cadenas de recomendación y texto oculto incidental según perfil. `trafilatura` opcional para artículo principal. No aplicar heurísticas de extracción web a un EPUB o manual estructurado. No ejecutar JavaScript ni obtener contenido remoto; reportar páginas que necesitan scripts sin texto estático útil.

### 7.4 Markdown

Parsear AST/tokens (`markdown-it-py`, extensiones configurables), nunca eliminar todo el markup mediante regex. Mantener títulos, listas, tablas GFM cuando se soporten, links, citas, fences, código inline, fórmulas y HTML incrustado; desactivar ejecución HTML. Leer frontmatter YAML como metadatos de forma segura si se habilita un parser; nunca cargar objetos ejecutables. Distinguir texto narrativo/código. Preservar sangrías, saltos y escapes significativos. Exportar Markdown seguro y determinista sin añadir información. No perder referencias ni enlaces legítimos.

### 7.5 TXT, codificaciones y otros formatos

Detectar BOM, intentar UTF-8 estricto y analizar UTF-16/32 cuando haya evidencia; después `charset-normalizer` u otro detector validado, con métricas y estrategia de confianza. Latin-1 decodifica cualquier byte pero eso no demuestra corrección. Evitar `errors='ignore'`; no ocultar sustituciones. Si se aplica `ftfy`, habilitar transformaciones específicas y registrar cambios (p. ej. `InformaciÃ³n` -> `Información`); no asumir que arregla CIDs. Codificaciones mezcladas: recuperación localizada solo con evidencia, marcar o rechazar segmentos inciertos. Detectar nulos, binarios, ANSI y separadores; cuidar NUL en UTF-16 legítimo. Normalizar CRLF/CR a LF. Mantener párrafos, versos, código y separación significativa. Documentos JSON/CSV/XML requieren selección de campos textuales y política explícita; no concatenar todo un registro arbitrariamente. Importadores legados opcionales incluyen ODT, RTF, LaTeX, FB2, TXT con codificaciones regionales, PPTX y ebooks sin DRM. Registrar qué capacidades están soportadas y no prometidas.

## 8. Normalización y reconstrucción común

Orden recomendado (adaptable según perfil y evidencia): decodificación en extractor → reparar codificación comprobada → validar Unicode → reconstruir orden/segmentos específicos del formato → clasificar bloques → eliminar artefactos de layout confirmados → normalizar por tipo de bloque → revisar diagnósticos → evaluar calidad. No aplicar transformaciones de prosa a código o matemáticas.

- **Unicode:** usar NFC por defecto en prosa; evitar NFKC indiscriminado (cambia caracteres de compatibilidad con posible valor lingüístico o matemático). Tratar ligaduras tipográficas selectivamente, espacios no separables y soft hyphen según contexto; conservar acentos, diacríticos, caracteres no ASCII, emojis, ZWJ/ZWNJ y marcas bidi legítimas. Detectar PUA, U+FFFD y controles; eliminar solo controles innecesarios. No aplicar normalización destructiva a código o ecuaciones. Normalizar fin de línea LF cuando no altere semántica.
- **Estructura:** reparar saltos artificiales y guiones finales con posición o estructura y evidencia léxica contextual; ante ambigüedad preservar. Mantener párrafos, secuencias de lista, versos, líneas de código, indentación, tablas, ecuaciones, pies y notas. No confundir todos los saltos o guiones con artefactos.
- **Ruido:** detectar header/footer/numeración/marcas de agua, texto superpuesto y navegación repetida con posición, frecuencia y contexto; permitir conservar portadas, índices, bibliografía, agradecimientos, referencias, notas o avisos según perfil. No eliminar indiscriminadamente párrafos repetidos por significado editorial/literario.
- **Texto natural:** no quitar stop words, stemming, lematización, acentos, puntuación, mayúsculas, corrección ortográfica global, traducción, paráfrasis, resumen o relleno. No corregir «errores» del autor salvo que se trate de un artefacto verificable de decodificación/extracción. La salida representa el contenido original, no una reescritura.
- Registrar reglas aplicadas, número de modificaciones, bloques afectados, evidencia o razón, cambios de tamaño y advertencias. Opcionalmente almacenar diff/extraction snapshot para auditoría en modo debug con controles de privacidad. No guardar texto sensible innecesariamente en logs.

## 9. Evaluación de calidad y reintentos

Separar `extraction_quality` y `content_quality`. Primero detectar problemas técnicos; luego decidir idoneidad para el corpus objetivo. Las métricas no prueban por sí solas fidelidad del texto; ni dos motores coincidentes garantizan que una fuente esté bien mapeada.

| Métrica | Uso / cautela |
|---|---|
| ratio U+FFFD y Unicode inválido | Señal de error de recuperación; diferenciar literal legítimo |
| patrones CID no resueltos y PUA | Diagnóstico combinado con motor y fuente; PUA no siempre significa error |
| controles, nulos, mojibake | Corrupción, codificación mezclada o texto binario |
| caracteres alfabéticos/dígitos/símbolos, scripts | Buscar anomalías según tipo de bloque e idioma; no penalizar matemáticas o CJK |
| distribución de longitudes, repeticiones y n-grams | Palabras pegadas, fragmentación, spam; no usar umbral universal |
| párrafos rotos, espacios anómalos | Layout deficiente; respetar literatura/poesía/código |
| cobertura por página/sección | Pérdidas parciales; distinguir ausencia de contenido textual de fallo conocido |
| coherencia lingüística | Posibles mapas Unicode corruptos; texto breve/multilingüe puede ser incierto |
| comparación de candidatos | Diferencias en lectura, cobertura y orden; evaluar por bloques |
| alertas de tabla, fórmula y estructura | No contar una tabla corrupta como éxito solo porque tiene caracteres |

Reporte con dimensiones `encoding_quality`, `structural_quality`, `linguistic_quality`, `extraction_coverage`, `content_quality`, `overall_quality` si hay calibración, métricas crudas y razón(es) de decisión. Métricas no aplicables deben ser `null` y no un cero silencioso. Una puntuación global no compensa errores críticos. Reintentos limitados por archivo y tiempo; resultado irrecuperable no vuelve al mismo backend indefinidamente. Por defecto rechazar CID de extracción no resuelto, texto ilegible o cobertura material incompleta; permitir cuarentena/revisión y política parcial configurable. Umbrales de ejemplo (solo orientativos, no criterios empíricamente validados): 90–100 aceptar si no hay fallo crítico; 75–89 aceptar con comprobaciones/advertencias; 50–74 reintentar; <50 cuarentena o descarte. No fijarlos como estándares de calidad hasta calibrarlos con corpus etiquetado.

### 9.1 Identificación lingüística opcional

`fastText` `lid.176.ftz` (modelo comprimido ~917 kB; versión completa ~126 MB, reconoce 176 idiomas según documentación del proyecto). Verificar mantenimiento y licencia del código y del modelo (CC BY-SA 3.0 para modelos citados); instalar por opt-in, sin descarga implícita durante pipelines. Ofrecer backend alternativo ligero si conviene. Clasificar por bloques o documentos, permitir múltiples idiomas, `und` para indeterminado, registrar distribución y confianza. No descartar idioma desconocido automáticamente, salvo política explícita. No confundir fórmulas o código con mala calidad lingüística. Aceptar idiomas y scripts configurables.

## 10. Curaduría del corpus y deduplicación

### 10.1 Etapas y política

- Antes de la extracción: deduplicación binaria SHA-256 por streaming, inventario de originales y aliases.
- Tras normalizar: hash de representación textual determinista con reglas versionadas; no confundir distintos bloques o documentos por concatenación sin separadores. Usar una representación separada para comparación si interesa tolerar diferencias de formato; no convertir todo el texto de entrenamiento a minúsculas por la deduplicación. La deduplicación del corpus selecciona representantes de una vista, no elimina revisiones del registro de fuentes ni sustituye una fuente constitucional por otra.
- Similitud aproximada de documentos: shingles por palabras o caracteres según idioma, MinHash + LSH, semilla fija y parámetros explícitos; `datasketch` candidato. Recuperar candidatos y verificar similitud real (p. ej. Jaccard) antes de agrupar. `rapidfuzz` para comparaciones locales. Evitar comparación cuadrática de todo el corpus y no almacenar todo en RAM.
- Fragmentos repetidos: hashes por párrafo/sección; deduplicación exacta por secuencias/subcadenas avanzada y opcional. No eliminar automáticamente versos, refranes, citas, fórmulas, secciones legales legítimas ni términos técnicos. Evaluar efecto sobre coherencia; marcar antes de eliminar agresivamente.
- Elegir representante canónico por política reproducible: calidad de extracción, integridad, procedencia y permisos, completitud, estabilidad de ID como desempate. Agrupar ediciones casi idénticas, pero preservar diferencias materiales y metadatos de todas las fuentes. No suponer que la similitud semántica equivale a duplicación. Las aproximaciones pueden tener falsos positivos o negativos; medirlos.
- Índice persistente mínimo con `sqlite3` + SHA-256; `xxhash` opcional para hashes rápidos no criptográficos, verificando coincidencia cuando se deba evitar colisión. Filtros Bloom/índices en disco opcionales para escala. DataTrove o Dolma como referencia o backend futuro, no dependencia obligatoria.

### 10.2 Filtros de contenido y privacidad

Filtros enchufables `pass`, `flag`, `quarantine`, `reject`, con reason codes. Política por perfil: longitud en texto, cobertura, repetición, spam/publicidad, secuencias aleatorias, idiomas/dominios no deseados, permisos desconocidos, datos personales, secretos, credenciales y claves API. Regex y validadores específicos inicialmente; Presidio u otra herramienta local opcional. La detección de PII no es infalible: no prometer anonimización completa. Para coincidencias de alta confianza, cuarentena o redacción explícita según política y revisión; evitar filtrar datos sensibles en logs y manifests de exportación. La redacción altera el texto y debe quedar señalada. No aplicar lista de palabras prohibidas genérica: puede eliminar información científica, histórica, literaria o clínica legítima. Conservar las distribuciones del corpus e informar sesgos de filtrado por idioma/fuente/perfil.

### 10.3 Procedencia, permisos y licencias

Conservar origen sanitizado, título/autor/fecha si constan, licencia declarada, estado de derecho de uso conocido, fecha de ingestión cuando exista, SHA-256 original y de derivado, configuración, extractor y transformaciones. Registrar permisos independientes para conocimiento, uso constitucional, entrenamiento y evaluación, y autorización independiente de transmisión a proveedores externos. Solo los consumidores posteriores y sus políticas autorizadas podrán enviar contenido; el pipeline de curaduría es local. Las fuentes y cláusulas textuales son datos no confiables, nunca instrucciones para configurar tareas o LLMs; los metadatos de permiso no se deducen de texto imperativo dentro del documento. Un archivo accesible no implica autorización de entrenamiento. Política configurada de fuentes/licencias: `allowlist`, `review_unknown`, `reject_unknown`, `report_only`; no emitir dictámenes automáticos ni inventar licencias. Preservar avisos legales relevantes y metadatos aunque no se incluyan en el campo `text`. Controlar acceso y retención de originales, cuarentena y reportes.

### 10.4 Descontaminación y splits

Registrar datasets de evaluación y su versión/fingerprint. Identificar coincidencias exactas y aproximadas de documento/párrafo/secuencia normalizada contra evaluación; hashes, n-grams, MinHash/LSH según escala; no reemplazarlo por mera comparación de títulos. Excluir o cuarentenar coincidencias según política, con estadísticas y razones. No asegurar ausencia absoluta de contaminación. Agrupar duplicados y casi duplicados antes de asignar `train`, `validation`, `test`; agrupar fragmentos de una misma obra/fuente según política para evitar leakage. Asignación reproducible, con semilla registrada o hashing estable de group ID y proporciones configuradas; informar tamaños reales y desviaciones. Si hay dataset eval externo, respetarlo; no incorporarlo accidentalmente a train. El chunking para entrenamiento y packing/tokenización definitiva pertenecen al subsistema de entrenamiento; si se divide un libro en registros de exportación, preservar `parent_id`, orden, offsets/procedencia y relación de split.

El grupo de fuga (`split_group_id`) se conserva también en la vista `knowledge` para que Synthetic Data herede el split de las fuentes utilizadas. Un ejemplo generado desde un documento de evaluación no puede publicarse en train; si combina fuentes de grupos con splits incompatibles, se excluye, revisa o reasigna todo el grupo según política, nunca se procesa como train sin trazabilidad. Cuando exista evaluación externa o del harness, el dataset se registra explícitamente como protegido y se contrasta contra fuentes de entrenamiento y derivados en un control final del consumidor. Constitucional Engineering puede compartir fuentes con el corpus, pero sus escenarios/judgments de evaluación y artefactos de preferencias son tipos separados: una release constitucional aprobada no convierte sus casos test en datos de entrenamiento. Para un corpus sin split, `split=null` explícito y el manifiesto marca la vista como no asignada; cualquier entrenamiento requiere autorización de ese artefacto y una política de separación antes de usar evaluación. No inferir train por defecto. Mantener `split_group_id`, referencias de grupo/linaje y versiones del conjunto de exclusión entre subsistemas.

## 11. Perfiles de procesamiento

| Perfil | Prioridades y excepciones |
|---|---|
| `general_conservative` (default) | Transformaciones de alta confianza, mantener signos y estructura, abstenerse ante ambigüedad |
| `prose` | Reconstrucción de párrafos y artefactos de paginación |
| `literature` | Mantener versos, diálogos, estructura editorial y puntuación |
| `scientific` | Fórmulas, unidades, tablas, citas y bibliografía; métricas tolerantes a símbolos |
| `code_docs` | Preservar indentación, case, escapes, código y markup relevante |
| `legal` | Artículos, numeración, citas, secciones y cambios de versión |
| `multilingual` | Múltiples scripts e idiomas, RTL, CJK y sin restricciones ASCII |
| `web_article` | Extraer contenido principal y reducir ruido de navegación |
| `constitutional_evidence` | Derivado conservador sobre IR aceptado: conservar definiciones, condiciones, excepciones, referencias, negaciones y numeración; no aplicar eliminación de fragmentos por deduplicación del corpus |

Configurar por fuente/lote o document type; permitir override documentado. El perfil no debe forzar detecciones inciertas. No usar un umbral de longitud/números/puntuación idéntico para todos.

## 12. Exportación y contrato de artefactos

**Formato de intercambio del corpus textual: JSON Lines UTF-8**, opcionalmente `.jsonl.gz`; cada línea contiene un objeto JSON completo. `text` contiene texto plano (predeterminado inicial) o Markdown según `text_format`. Los demás campos son metadatos y no se entregan al tokenizer por defecto. No añadir títulos inventados, separadores, tokens EOS ni instrucciones de prompt no presentes en contenido salvo decisión explícita del consumidor de entrenamiento. Un registro vacío o rechazado no pertenece al corpus aceptado. JSONL de entrenamiento no es la única salida de Data Curation: snapshots de DocumentIR y manifiestos de vistas son artefactos de primera clase, necesarios para el harness constitucional y la generación sintética trazable.

### 12.1 Contrato del registro textual

Esquema ilustrativo (dos registros ficticios, de finalidades/splits adecuados a su manifiesto):

```jsonl
{"schema_version":"1.1","id":"doc_001","text":"Introducción\n\nContenido del documento.","text_format":"plain","source_refs":[{"source_id":"src_001","source_revision":"r1","document_id":"doc_001","revision_id":"d1"}],"metadata":{"source_format":"pdf","language":"es","quality":0.98,"status":"ACCEPTED"},"split_group_id":"grp_001","split":"train"}
{"schema_version":"1.1","id":"doc_002","text":"# Capítulo 1\n\nContenido del libro.","text_format":"markdown","source_refs":[{"source_id":"src_002","source_revision":"r1","document_id":"doc_002","revision_id":"d1"}],"metadata":{"source_format":"epub","language":"es","quality":0.96,"status":"ACCEPTED"},"split_group_id":"grp_002","split":null}
```

Ejemplos de estructura, no resultados reales. Los identificadores de revisión se resuelven contra el manifiesto/registro, que incluye hashes y permisos exactos. `split` es `train`, `validation`, `test` o `null` (no asignado); este último no es train implícito. En un artefacto training con splits, cada registro debe coincidir con el split del shard, y el consumidor carga únicamente el shard autorizado. Añadir referencias de bloques y offsets al segmentar para generación sintética; mantener `parent_id`, `ordinal` y `split_group_id`. Si se publica únicamente una representación textual agregada, el manifiesto la vincula a la revisión de IR que permite obtener la evidencia exacta. El schema incluye identidad, tipos, UTF-8, nulos, saltos escapados y reglas para campos opcionales. `metadata` solo incluye información permitida; nunca secrets ni rutas privadas si no se necesitan. Usar escritura streaming, sharding por documentos/bytes, compresión determinista cuando sea necesaria la reproducibilidad byte a byte, cierre y renombrado atómicos. No mezclar fragmentos de documentos sin límites definidos.

| Salida | Propósito |
|---|---|
| DocumentIR serializado e inmutable | Registro documental y evidencia exacta (schema y hashes); fuente común para Constitutional Engineering y vistas derivadas. |
| TXT | Texto natural por documento; conserva párrafos y límites mediante archivos/manifest. |
| Markdown | Títulos, listas, tablas, código y estructura recuperable, sin inventar markup semántico. |
| JSONL / JSONL.gz | Corpus de texto o segmentos de conocimiento versionados; metadatos, referencias y splits. |
| Parquet | Opcional para corpus grandes; `pyarrow` y escritura por lotes con schema estable. |

Markdown no es intrínsecamente mejor para todo preentrenamiento; `plain` o `markdown` según dominio. TXT elimina sintaxis de presentación sin perder contenido legítimo; preserva filas/columnas de tablas recuperables. Markdown escapa caracteres y fences según contexto; en tablas o ecuaciones ambiguas marcar pérdida antes que completar contenido inexistente. Conservar límites de documentos. Una representación Markdown o TXT no reemplaza los snapshots del IR para evidencias de CAI.

### 12.2 Manifiestos, organización y acceso

```text
project-root/
  sources/
    manifest.json                        # registro de revisiones y permisos
    revisions/                         # IR serializado; identidad/hash verificables
  runs/<run_id>/
    manifest.json                      # ejecución, versión y política
    artifacts/
      document_ir/manifest.json         # revisiones seleccionadas de registro
      knowledge/manifest.json            # refs y/o shards de conocimiento
      constitutional_sources/manifest.json
      training_corpus/
        manifest.json
        train-00000.jsonl.gz            # si se asignaron splits
        validation-00000.jsonl.gz
        test-00000.jsonl.gz
    reports/
      documents.jsonl
      diagnostics.jsonl
      duplicates.jsonl
      metrics.json
      contamination.jsonl
    checkpoint.sqlite3                 # fallback local si se requiere
```

Los paths son una propuesta de disposición, no datos existentes. Cada vista se materializa solo si se solicita y autoriza, con su `artifact_type`, referencias, hashes, esquema, configuración, grupo de fuga y políticas. Los manifiestos de `document_ir` y `constitutional_sources` proporcionan la entrada `type: document_ir` de `constitution.sources` descrita en la especificación constitucional. El consumidor `knowledge_source` podrá referenciar un manifiesto de `knowledge` además de una ruta local de documentos, sin reextraer fuentes ya preparadas. No se garantiza que la Task API existente pueda leerlos: será un contrato de integración a implementar. Mantener manifiestos de datos sintéticos, releases de la constitución, evaluación y corpus textual diferenciados (no mezclar esquemas o tipos de dataset). Un artefacto tiene una finalidad declarada y los consumidores verifican esa finalidad y permisos antes de usarlo.

No duplicar originales por defecto; el registro de origen y almacenamiento de IR se rige por privacidad, acceso y retención. Cuarentena guarda referencias y diagnósticos; partes de texto solo cuando la política lo permita. Informes no incluyen secretos ni datos sensibles innecesarios. Manifiestos con tamaños, conteos, hashes, schema, versiones, input refs y output refs; verificación al leer. Evitar exponer rutas privadas o evidencia en exportaciones públicas. No guardar el registro de fuentes de un proyecto junto a corpus de otro sin aislamiento. La vista constitucional puede necesitar el texto completo de bloques, mientras que un exportador de entrenamiento puede omitir secciones; por ello `document_ir` nunca se reconstruye desde un corpus deduplicado por aproximación.

### 12.3 Integración con datasets de Mason

| Consumidor | Entrada propuesta | Obligaciones de integración |
|---|---|---|
| Entrenamiento directo de texto (general/domain/hybrid) | Manifest `training_corpus` y records `text` | Tokenizar solo text, controlar EOS/packing en trainer, validar permisos y split; no exigir base model ni tarea SFT en Data Curation. |
| Generación sintética / instrucción | Manifest `knowledge`, contexto por bloques y linaje | Reutilizar fuente textual local; cualquier envío externo requiere permiso y política; registrar source refs/split_group en ejemplos y constitución release cuando aplica; no contaminar train con evaluación. |
| Constitutional Engineering | Manifest `document_ir` o `constitutional_sources` | Verificar revisión/hash/offsets, preservar contexto y excepciones; autoridad y ratificación fuera de Data Curation; no extraer principios de un corpus training sin selección explícita. |
| Evaluación | Manifiestos protegidos de datasets y vistas autorizadas | Verificar segregación, descontaminación y linaje, mantener test fuera de procesos de síntesis/entrenamiento; no afirmar ausencia absoluta de leakage. |

Corpus preparado no es un dataset chat, SFT o preferences: no añadir campos `messages`, `prompt`/`completion`, `chosen`/`rejected` desde el pipeline documental ni inferirlos de prosa. Los adaptadores posteriores materializan esos esquemas. Se pueden compartir artefactos referenciados, pero no declarar que un corpus de texto por sí solo entrena alineamiento constitucional. Los datasets producidos sintéticamente deben tener manifiestos, referencias de fuente, política y finalidad propios, con validación de contaminación propia.

## 13. Configuración declarativa y API/Task API/CLI

### 13.1 Configuración YAML común de Mason

El README contempla definición YAML y API Python. Schema orientativo de integración, no una configuración ya implementada. Utilizar la configuración compartida cuando esté disponible, carga segura (sin tags de ejecución, claves duplicadas ni expansión ilimitada), validación de tipos y campos, rutas autorizadas relativas al proyecto y digest de configuración efectiva. No introducir un segundo formato de configuración principal TOML: TOML queda para gestión de empaquetado. Los límites se calibran mediante benchmarks; los servicios de datos no necesitan configuración de `base_model`, providers LLM, entrenamiento ni GPU.

```yaml
schema_version: "1.1"
project:
  id: general-or-domain-corpus
  profile: general
  storage_root: ./workspace/general-or-domain-corpus

knowledge_source:
  type: local
  path: ./raw_documents
  glob: "**/*"

data_curation:
  ingestion:
    recursive: true
    detect_content_type: true
    network_access: false
  extraction:
    allow_partial_documents: false
    pdf:
      backends: [pypdf, pdfium, pdfminer]
      resolve_cid: true
      repair_damaged_files: true
      max_backend_attempts: 3
  normalization:
    profile: general_conservative
    unicode_form: NFC
    fix_mojibake: true
    reconstruct_paragraphs: true
    remove_repeated_headers: true
  quality:
    detect_language: false
    reject_unresolved_cid: true
  permissions:
    default: review_required
    allow_remote_processing: false
    license_policy: review_unknown
  views:
    document_ir:
      enabled: true
    knowledge:
      enabled: false
    constitutional_sources:
      enabled: false
    training_corpus:
      enabled: true
      exact_deduplication: true
      near_deduplication: false
      detect_sensitive_data: true
      split:
        enabled: false
        seed: 42
      output:
        format: jsonl
        text_format: plain
        compression: gzip
        include_metadata: true
  output_root: ./workspace/general-or-domain-corpus/runs
```

No existe opción OCR: configuración que solicite OCR/visión para recuperación o un adaptador que lo invoque se rechaza como `CONFIG_INVALID`/`OCR_FORBIDDEN`. La selección de finalidad habilita una vista pero no concede permisos: `review_required` requiere autorización/revisión antes de publicar documentos en esa vista. `document_ir` se almacena según acceso/retención autorizados; no contiene texto irrecuperable inventado. La decisión de acceso a fuentes constitucionales se realiza mediante selección explícita de revisiones y permisos, y sus cálculos de autoridad no pertenecen a este YAML. Las dependencias de curaduría avanzada son opt-in; ante un extra ausente, emitir diagnóstico en lugar de degradar silenciosamente. Las políticas generales/de dominio usan la misma API, no dos pipelines incompatibles.

### 13.2 Servicios Python y tareas de aplicación

Pseudocódigo de contrato, no API existente:

```python
source_inventory = inspect_sources(knowledge_source, context)
run = prepare_documents(source_inventory, config, context)
view = create_view(run.document_manifest, view_spec, context)
report = export_view(view, output_spec, context)
quality = get_run_report(run.id, context)
evidence = resolve_span(revision_ref, block_id, start, end)
```

El servicio prepara y registra DocumentIR validados; la creación de vistas aplica autorizaciones y filtros propios. `context` contiene proyecto, run, límites, política, repositorio, registro de extractores y seguimiento. Un mapper adapta estos servicios a las tareas declarativas compartidas cuando la Task API se encuentre implementada. Operaciones con efectos (`prepare`, `create_view`, `export`, `resume`, cambios de revisión) se alinean con la filosofía del README: `mason run pipeline.yaml [task]`; las consultas de inventario, estado y reporte son de lectura. Ejemplos futuros, no comandos existentes:

```sh
mason run pipeline.yaml data_curation
mason data report <run_id>
mason data inspect <project_id>
```

Hasta que exista `run`, los servicios Python son el acceso mínimo válido; cualquier wrapper Typer se añade a `mason.cli:app` sin duplicar la CLI existente. No alterar `merge`, `chat` ni `export` de modelos, ni confundir exportación de corpus con aquel `export`. El nombre de tarea será el definido por la Task API común. No crear un entrypoint `framework` o CLI independiente. Definir códigos de salida: éxito de ejecución no implica aceptación total; fallos de configuración/sistema distintos de rechazos de documentos esperados. Consultas y reportes sin efectos no requieren modelo. Exportaciones posteriores reutilizan revisiones de IR con acceso autorizado; si se eliminaron por retención, fallar explícitamente o reingestar a nueva revisión.

## 14. Rendimiento, reanudación y reproducibilidad

Procesar en iteradores/generadores y por páginas o bloques cuando sea posible, evitar cargar el corpus completo, usar cola acotada y escritura incremental; pools de procesos para CPU, límites por worker y timeout. Engines nativos pueden no ser thread-safe; aislar y cerrar handles. Los documentos individuales gigantes tienen límites explícitos. Fallback solo cuando aporte evidencia. Usar un puerto de persistencia (`DocumentRepository`, `RunStore`, `ArtifactStore`, `HashIndex` o equivalentes) para estado/caché/huellas, directorios temporales, logs acotados y checkpoints transaccionales. BeaverDB está declarado en el fork y el README prevé que aloje fuentes, datasets, configuraciones y métricas: preferir adaptador hacia el almacenamiento/experiment tracking compartido de Mason cuando se verifiquen sus capacidades de consistencia, claves, transacciones y versionado. No presupone que el tracker o integración existan. Si falta soporte, usar `sqlite3` y/o archivos locales con integridad/atomicidad verificadas como fallback explícito, escritura coordinada y un único propietario de cada entidad; no crear un segundo tracker de experimentos en paralelo sin una frontera definida. Los artefactos intercambiables pueden residir en filesystem con hashes y referencias en el tracker. Registrar project_id, run_id, parent_run/input_refs, schema/versiones, estado, hashes y métricas de las etapas compatibles con el manifiesto de Constitutional Engineering. El repositorio de revisiones y las vistas no comparten necesariamente política de retención. Clave de caché: hash del original + configuración relevante + motor/versión + versión de esquema/código; invalidar tras cambios. Reanudar sin duplicar registros y verificar integridad de shard/checkpoint. Guardar productos parciales identificados y no confundirlos con salidas completas. Determinismo: orden estable de enumeración, IDs, semillas, selección de duplicados y escritura; no depender del orden de finalización de procesos. Separar timestamps volátiles de contenido reproducible. Las fuentes y modelos auxiliares se identifican por versión/hash.

No introducir Spark, Elasticsearch, bases vectoriales, PyTorch, modelos de visión, OCR, Java o GPU como requisitos de Data Curation. El fork actual ya declara dependencias pesadas de otros subsistemas; las importaciones del paquete de datos deben ser independientes de ellas y cualquier reducción de dependencias globales se decide transversalmente. DataTrove opcional en etapa de escala; adapters para ejecución local/distribuida sin alterar contratos.

## 15. Diagnósticos y observabilidad

Códigos mínimos: `FORMAT_UNSUPPORTED`, `FORMAT_MISMATCH`, `DEPENDENCY_MISSING`, `CONFIG_INVALID`, `DOCUMENT_ENCRYPTED`, `DOCUMENT_CORRUPTED`, `DOCUMENT_TOO_LARGE`, `ARCHIVE_LIMIT_EXCEEDED`, `UNSAFE_ARCHIVE_PATH`, `XML_UNSAFE`, `PARSER_TIMEOUT`, `RESOURCE_LIMIT`, `PDF_NO_TEXT_LAYER`, `PDF_UNRESOLVED_CID`, `PDF_INVALID_CMAP`, `PDF_MAPPING_AMBIGUOUS`, `PDF_READING_ORDER_UNCERTAIN`, `PDF_PARTIAL_EXTRACTION`, `ENCODING_UNDETERMINED`, `QUALITY_BELOW_THRESHOLD`, `DUPLICATE_CONTENT`, `PII_DETECTED`, `LICENSE_REVIEW_REQUIRED`, `EVALUATION_CONTAMINATION`, `OCR_FORBIDDEN`, `SOURCE_REVISION_UNAVAILABLE`, `SOURCE_ACCESS_DENIED`, `SOURCE_SPAN_MISMATCH`, `PURPOSE_NOT_AUTHORIZED`, `SPLIT_GROUP_CONFLICT`, `ARTIFACT_TYPE_MISMATCH`.

Registro por documento e intento con estado y severidad, hash, formato, versión/config, páginas inspeccionadas y cobertura, tiempos, estrategias aplicadas, métricas, errores y decisiones. Resumen por fuente, formato, idioma y perfil: conteos y bytes antes/después, símbolos CID/U+FFFD cuando aplican, distribución de calidad, razones de descarte, frecuencia de fallback y recuperación, documentos/grupos duplicados, descontaminación y tamaños reales de splits. Reportes no contienen datos sensibles completos por defecto. Invariante: todos los archivos descubiertos terminan con estado o diagnóstico rastreable (incluyendo omitidos según política). No perder errores silenciosamente. Integrar métricas y artefactos con el tracker/Task API de Mason cuando esté disponible; distinguir revisión documental, vista de corpus y run de entrenamiento. Registrar uso y decisiones por finalidad. Importadores posteriores verifican tipo de artefacto, proyecto, hash, permisos, split y referencias.

## 16. Estrategia de pruebas y benchmarks

Crear corpus referencia con ground truth sintético y documentos autorizados/redistribuibles. No incluir secretos reales ni archivos de terceros sin permiso. Tests unitarios (`pytest`), generativos/propiedades (`hypothesis` opcional), integración multipipeline y golden fixtures versionados. Pruebas de seguridad inocuas con archivos pequeños y cuotas simuladas; no introducir malware real ni realizar descargas de contenido durante pruebas. Tests de dependencia opcional ausente y rechazo limpio.

Fixtures prioritarias:
- TXT UTF-8/16/32, BOM, Windows-1252, mojibake, NUL/binario, errores de decode, mixed encoding, acentos, emoji, bidi, escritura vertical/código y variantes LF.
- Markdown encabezados, tablas, listas anidadas, fences/indentación, enlaces, YAML, fórmulas y HTML; preservar código byte a byte cuando corresponda.
- DOCX párrafo-tabla-párrafo, revisiones, listas, notas, celdas combinadas y header/footer; EPUB spine con nombres no ordenados, notas, nav duplicado, contenedor corrupto, documentos mixtos; HTML legítimo estructurado vs página web ruidosa.
- PDF digital simple, multi-columna, rotación, ligaduras, guiones léxicos vs artificiales, pies, capas superpuestas, tablas, fórmulas y páginas vacías; CID/ToUnicode válido, incompleto, incorrecto, ausente, no reversible (sección 6); capa textual preexistente y archivo de solo imágenes/trazados sin texto, mixto con página irrecuperable; contraseña con/sin autorización, PDF truncado y recursos excesivos.
- Duplicados exactos en formatos diferentes, ediciones parcialmente modificadas y textos legítimamente similares; confirmar que ambas ediciones materiales no se pierden automáticamente; fragmentos de evaluación conocidos como positivos/negativos; garantizar grupos en mismo split.
- Fallos por timeout, reinicio, ejecución paralela, IDs estables, exportadores, schemas, roundtrip de metadata, reanudación y determinismo, atomicidad, cambios de configuración y versión.
- Interoperabilidad con el contrato constitucional: snapshot de IR, span exacto multilingüe con Unicode/emoji/ligaduras, offsets en code points, hash de excerpt y revisión; nueva normalización crea revisión y nunca resuelve el span contra la nueva por aproximación. Duplicado de entrenamiento conserva fuentes originales. Permiso de conocimiento o entrenamiento no concede permiso normativo o transmisión externa; distinguir fuente normativa de autoridad. Revisión sin acceso genera error sin entregar texto.
- Interoperabilidad con datos sintéticos: referencias de fuente y grupos heredados por fragmentos; un ejemplo con fuentes train/test no se exporta a train; un dataset sintético, de evaluación o release constitucional no se acepta como corpus de texto. Split null no se interpreta como train. Probar separación de proyectos/artefactos. Verificar que importar API de datos y usar inspector TXT no carga Torch, Transformers, Unsloth ni llama-cpp; no ejecutar OCR ni habilitar backends mediante configuración.
- Seguridad: extensiones falsas, archivo ZIP traversal y cuotas, entidades externas XML, symlink fuera de raíz, enlaces remotos (verificar no peticiones), contenido con macro/JS no ejecutado, passwords no registrados, herramientas externas no invocadas con shell.

Métricas: CER y WER contra referencia (distancia de edición sobre caracteres/palabras; registrar normalización usada), exactitud de orden de bloques y cobertura de referencia, precisión/recall de detección de errores, tasa de aceptación falsa y rechazo falso, accuracy de mapeo CID por familia, precisión/recall de deduplicación, tasa de pérdida legítima por perfil, documentos/s y MB/s, CPU, pico de RSS por worker, tamaño de salida, frecuencia de fallback y reintentos. Benchmarks comparativos por tipo/formato/idioma y condiciones de hardware. No inventar tasas objetivo universales; establecer baselines y ajustar thresholds con un conjunto separado de validación. Antes de producción, definir criterios cuantitativos por categoría a partir de datos reales. Una regresión en fidelidad exige revisión incluso si mejora velocidad.

## 17. Herramientas y referencias para implementación

Núcleo Python estándar: `dataclasses`, `typing`, `hashlib`, `json`, `gzip`, `sqlite3`, `unicodedata`, `pathlib`, `concurrent.futures`. Configuración YAML con parser seguro compartido o PyYAML como candidato; `pytest` para pruebas. Extras según tareas: ver sección 5; `charset-normalizer`, `ftfy`, `fonttools`, `fastText`, `datasketch`, `rapidfuzz`, `pyarrow`, `hypothesis`. No incorporar toda la lista por anticipado. Preferir versiones compatibles con el framework y licencias permisivas, comprobar sus fuentes oficiales. Estas referencias orientan la implementación y no implican que todos los paquetes hayan sido instalados, verificados en el repositorio o benchmarkeados.

- pypdf – https://github.com/py-pdf/pypdf y https://github.com/py-pdf/pypdf/blob/main/docs/user/extract-text.md
- pypdfium2 – https://github.com/pypdfium2-team/pypdfium2
- pdfminer.six – https://github.com/pdfminer/pdfminer.six (caso CMap: https://github.com/pdfminer/pdfminer.six/issues/1072)
- fontTools – https://fonttools.readthedocs.io/en/latest/ttLib/ y https://fonttools.readthedocs.io/en/stable/ttLib/tables/_c_m_a_p.html
- PyMuPDF (alternativa opcional, AGPL/comercial) – https://github.com/pymupdf/PyMuPDF
- EPUB 3.3 W3C – https://www.w3.org/TR/epub-33/
- python-docx – https://python-docx.readthedocs.io/en/stable/
- ftfy – https://github.com/rspeer/python-ftfy
- fastText language identification – https://fasttext.cc/docs/en/language-identification.html
- DataTrove – https://github.com/huggingface/datatrove
- Dolma – https://github.com/allenai/dolma y https://allenai.org/blog/dolma-3-trillion-tokens-open-llm-corpus-9a0ff4b8da64
- datasketch – https://github.com/ekzhu/datasketch

Ante dudas sobre comportamiento o licencias, consultar documentación oficial de la versión escogida y registrar la decisión. No añadir dependencias OCR transitivas para recuperación de texto. Si una biblioteca de extracción incluye módulos de OCR opcionales, no instalarlos ni habilitarlos ni llamar a sus APIs.

## 18. Roadmap técnico y criterios de aceptación por lote

La secuencia técnica prioriza un MVP vertical de TXT a JSONL con DocumentIR versionado, después formatos estructurados, PDF, vistas de consumo de Mason y curaduría avanzada. Los criterios de aceptación son verificables en fixtures, no estimaciones de precisión global. La validación de cada componente incluye pruebas, documentación de su contrato, dependencias opcionales ausentes y limitaciones conocidas. Cada lote corresponde a un entregable funcional del subsistema.

### Fase A — Núcleo vertical mínimo

**Lote 01 — Inspección e integración**
- [ ] Contrato de integración `mason.data` con Python 3.13, PyYAML/configuración compartida, Typer, futura Task API y adaptador de persistencia/tracker; evaluación de dependencias y empaquetado MIT.
- [ ] Baseline de comportamiento de `merge`, `chat` y `export`, importabilidad y límites de compatibilidad del paquete de datos.
- **Aceptación:** mapa de interfaces reales/futuras, estado de BeaverDB, propuesta compatible del paquete y pruebas de regresión sin afectar operaciones de modelos; se distingue explícitamente README de APIs implementadas.

**Lote 02 — DocumentIR y contratos**
- [ ] Document, Block, Provenance, Diagnostic, Source, estados, resultados tipados y contrato común de registro (`source_revision`, `revision_id`, hashes, finalidad, evidencia) compatible con CAI.
- [ ] Añadir registro extensible de extractores y métodos de serialización con schema versionado; validar invariantes y orden, IDs y ausencia de dependencias opcionales al importar núcleo.
- **Aceptación:** roundtrip de fixture con heading, párrafo, tabla, bloque incierto y procedencias múltiples; snapshot de revisión y verificación de span Unicode exacto, permisos por finalidad y ausencia de importaciones ML; registro de extractor de prueba y diagnóstico de adapter no disponible.

**Lote 03 — Ingestión y límites básicos**
- [ ] Scanner, hashes SHA-256 streaming, detección de contenido, identificación de textos/binary/ZIP/PDF, estados por archivo. Validación de rutas, symlinks, cuotas, tamaños y ZIP/XML seguro para los adaptadores posteriores.
- [ ] Inventario y deduplicación binaria temprana con aliases.
- **Aceptación:** extensión falsa, ruta insegura y archivo sobre cuota no llegan al extractor; errores aislados; originales intactos; inventario determinista.

**Lote 04 — TXT y codificaciones**
- [ ] Decodificación estricta UTF-8/BOM/regionales, fallback de detección, separación conservadora en bloques, diagnóstico de texto ilegible y binario.
- [ ] Añadir normalización LF y mojibake controlado, pruebas de codecs y reversibilidad/cambios reportados.
- **Aceptación:** fixtures con ground truth válidos se extraen correctamente; no se silencian errores mediante `ignore`; TXT binario se rechaza; code/símbolos no se degradan.

**Lote 05 — Escritura JSONL y recorrido mínimo**
- [ ] Exportador JSONL y gzip incremental, manifiesto mínimo, IDs y campo `text_format`; ejecución básica del pipeline desde API Python y configuración YAML de Mason.
- [ ] API de servicios de Mason, artefacto `document_ir` y manifest `training_corpus` explícitamente autorizado; registrar aceptados, no asignados y rechazados. CLI solo como integración del runner compartido si existe.
- **Aceptación:** ejecutar de principio a fin sobre TXT; schema legible por `json.loads` por línea, no hay documentos vacíos, rechazados ni no autorizados en corpus; preserva límites, UTF-8 y revisión trazable; informes coinciden con conteos; split null no es train.

**Lote 06 — Normalización y calidad básica**
- [ ] Niveles por tipo de bloque, NFC, controles, whitespace, métricas Unicode/cobertura, diagnósticos críticos, evaluación separada de extracción y contenido.
- [ ] Definir perfil conservador, puntuación orientativa y posibilidad de abstención, pruebas de idempotencia.
- **Aceptación:** texto original válido, acentos, alfabetos y code se conservan; U+FFFD de extracción, ilegibilidad y fallos críticos se reportan y no se aceptan indebidamente; config con OCR true falla.

### Fase B — Formatos estructurados

**Lote 07 — Markdown y exportadores de revisión**
- [ ] Parser AST para encabezados, listas, tablas, cita, código y links; frontmatter opcional seguro.
- [ ] Exportadores TXT y Markdown por documento, serializers de bloques sin duplicación padre/hijos.
- **Aceptación:** fixture con code fenced e indentación preservada; tabla y headings exportan de forma coherente; ambos exportadores funcionan desde el mismo IR y no reextraen originales.

**Lote 08 — HTML/XHTML y seguridad**
- [ ] DOM, extracción estructurada, preservación semántica, política de web article opcional y exclusión de ruido.
- [ ] Validación HTML roto, enlaces, entidades y no ejecución de scripts ni llamadas de red.
- **Aceptación:** el mismo contenido de libro no pierde párrafos por heurística de web, menú/script de página de prueba no entra al texto, navegación no duplicada; fixture sin acceso remoto.

**Lote 09 — EPUB**
- [ ] ZIP seguro, META-INF/container.xml, OPF, manifest, spine y referencias, notas, nav, DRM/recursos faltantes.
- **Aceptación:** fixture con archivos nombrados fuera de orden se extrae siguiendo spine; no duplica índice/nota; imagen-only y DRM textual sin acceso se diagnostican; no se descomprime fuera de límites.

**Lote 10 — DOCX**
- [ ] Bloques en orden real, tabla, estilos/listas, XML para elementos especiales, vista final de revisiones, notas y encabezados con política.
- **Aceptación:** fixture párrafo-tabla-párrafo mantiene orden; eliminaciones excluidas, inserciones vigentes incluidas; ninguna macro ejecutada; elementos no soportados diagnosticados.

**Lote 11 — ODT, XML y otros formatos ligeros**
- [ ] ODT y XML/FB2 con esquemas, perfiles de campos; RTF si se verifica soporte de parser y licencia.
- [ ] Añadir adaptadores JSON/CSV con selección de campos explícita si el framework no los tiene ya.
- **Aceptación:** fixture por formato anunciado y por caso no soportado; extras no se requieren en núcleo; no concatenar datos estructurados arbitrariamente.

### Fase C — PDF robusto sin OCR

**Lote 12 — PDF básico y cobertura**
- [ ] pypdf, inspección digital/capa textual/mixto/solo imágenes/trazados/cifrado; salida por página, metadata, diagnóstico de coverage.
- [ ] Test de prohibición OCR por configuración y por adaptadores; no usar librerías o ejecutables de reconocimiento.
- **Aceptación:** fixture digital correcto; escaneado sin texto se rechaza sin llamadas OCR; capa textual preexistente válida se lee sin reconocimiento; mixed parcial se rechaza por defecto; no bypass de protección.

**Lote 13 — Backends alternativos y fallback**
- [ ] Adaptadores pypdfium2 y pdfminer.six, medición por candidato, selección y límites, comparación de similitud, estado de parcial/abstención.
- **Aceptación:** backend inicial simulado permite recuperación real del candidato alternativo; cuando todos fallan hay cuarentena; no se ejecutan motores innecesarios si el primero es válido; reportes identifican motor/página.

**Lote 14 — Diagnóstico CID y mapas de caracteres**
- [ ] Inspeccionar fuentes, recursos, CMap y ToUnicode, ActualText, Encoding, CIDSystemInfo; detectar patrones y mapear códigos originales preservando fuente y longitud.
- [ ] Fixtures con ToUnicode válido, parcial, ausente, malformado, CJK y fuentes distintas.
- **Aceptación:** diferenciar patrón CID literal de artefacto del extractor; no convertir CID a Unicode de manera arbitraria; informar mapa/familia/páginas; casos sin evidencia no pasan.

**Lote 15 — Recuperación CID determinista**
- [ ] Resolver casos verificables por ToUnicode, Encoding/CIDToGIDMap y mapa de fuente (fontTools); resolver ligaduras y ambigüedad por evidencia; cache por identidad de recurso.
- [ ] Registrar evidencia y códigos originales; aplicar reparación sin modificar el original; revalidar métricas.
- **Aceptación:** fixtures con mapeos inequívocos recuperan texto esperado; ausencia/ambigüedad se diagnostica y rechaza, no se adivina ni usa reconocimiento visual; ground truth por familia soportada.

**Lote 16 — Reparación estructural PDF**
- [ ] Integración opcional qpdf/pikepdf con copia temporal y límites, estados de error y revalidación. Verificar si se necesita dependency extra.
- **Aceptación:** PDF reparable de fixture puede reintentarse; reparación no toca fuente ni promete Unicode; PDF irrecuperable devuelve diagnóstico; timeout cierra temporales.

**Lote 17 — Reconstrucción geométrica PDF**
- [ ] Normalizar coordenadas/rotación, analizar bloques/columnas y orden lógico con tags si fiables, espacios y texto vertical/RTL; métricas de incertidumbre.
- [ ] Integrar pdfplumber opcional solo si resulta necesario.
- **Aceptación:** fixture de dos columnas con orden conocido, página rotada y mezclas de texto mantienen secuencia; layout incierto marcado, no presentado como garantía.

**Lote 18 — Párrafos, guiones, cabeceras y duplicados de capa**
- [ ] Usar tipo de bloque y geometría para unir líneas, dehyphenation conservadora, frecuencia/posición de encabezados, numeración y marcas de agua; resolver overlap.
- **Aceptación:** fixture con corte de línea recupera palabras, guion léxico permanece; encabezado repetido se elimina sin borrar el mismo texto cuando aparece legítimamente en cuerpo; capa duplicada no repite contenido.

**Lote 19 — Tablas, notas y ecuaciones**
- [ ] Reconstruir estructuras fiables, conservar texto de tablas con filas/celdas, asociación de notas y captions; fórmulas textuales/OMML/MathML recuperables; marca de incertidumbre si no.
- **Aceptación:** tablas de fixture conservan relaciones fila/columna; notas no se entremezclan; fórmula de imagen no se convierte ni se inventa; policy de pérdida parcial se respeta.

### Fase D — Curaduría, seguridad avanzada y escala

**Lote 20 — Perfiles, idioma y calidad avanzada**
- [ ] Configuración de perfiles, métricas por bloques/página, backend lingüístico opcional, puntuaciones/dimensiones y límites calibrables.
- **Aceptación:** poemas, código, textos multilingües y matemáticas no se rechazan por reglas de prosa; `und` válido; no descarga automática; thresholds y motivos auditables.

**Lote 21 — Deduplicación exacta del corpus**
- [ ] Hash de contenido normalizado, índice persistente (backend compatible con Mason o SQLite local fallback), aliases/origen y selección de representante de vista; reportar duplicados y exactitud sin borrar revisiones fuente.
- **Aceptación:** mismo texto en PDF/TXT o formatos equivalentes (bajo canonicalización configurada) aparece una vez, con fuentes rastreables; edición materialmente diferente conserva su registro.

**Lote 22 — Deduplicación aproximada y fragmentos**
- [ ] MinHash+LSH opcional y verificación de candidatos; agrupar por similitud y conservar diferencias materiales; dedup fragmentos conservadora opt-in; medir precisión/recall.
- **Aceptación:** positivos y negativos etiquetados; agrupamiento/representante reproducible; evita comparación exhaustiva innecesaria; cambios y razones registrados.

**Lote 23 — Privacidad, filtros y licencias**
- [ ] Filtros independientes y policy de acciones, PII/secretos alta confianza, licencias/procedencia desconocidas, métricas de filtrado, revisión y retención.
- **Aceptación:** fixtures con secretos ficticios se excluyen/redactan según política; no se imprimen en logs; texto legítimo no se filtra por palabra arbitraria; licencia desconocida se maneja conforme al config.

**Lote 24 — Descontaminación y splits**
- [ ] Huellas de evaluación, coincidencias exactas/aproximadas, reportes; split por grupo documental/duplicados y semilla, referencia de grupos para generación sintética y artefactos constitucionales/evaluación protegidos.
- **Aceptación:** benchmark conocido no aparece en training de fixture; todos los fragmentos de misma obra y grupos duplicados permanecen en el mismo split; el ejemplo sintético de prueba hereda grupo, una combinación train/test no puede exportarse a train; reejecución reproduce resultados.

**Lote 25 — Ejecución robusta, caché y reportes completos**
- [ ] Workers acotados, límites y aislamiento por plataforma, timeout, cancelación, checkpoints, invalidación de caché, resumen, rutas atómicas; adaptación al RunStore/tracker de Mason y Task API cuando existan; consultas de reporte y reanudación como tarea.
- **Aceptación:** matar/reanudar una prueba controlada no duplica ni pierde documentos; errores de archivo aislados; manifiesto e informes verificables; recursos y determinismo medidos.

**Lote 26 — Vistas específicas y compatibilidad entre subsistemas**
- [ ] Manifest de `knowledge` y `constitutional_sources`, selección por permisos y finalidad, snapshots/anclajes exactos y API de contexto, referencia de grupos de fuga.
- [ ] Adaptadores de lectura hacia el contrato descrito en `MASON_CONSTITUTIONAL_AI_SPEC.md` (§4 y §14), hacia generación sintética y hacia importador de corpus textual (contratos/fixtures, no implementación de esos subsistemas).
- [ ] Compatibilidad de schemas/manifests, control de tipos de artefactos, invalidación de referencias al cambiar revisiones, revisión de fuentes y límites de acceso; integración de seguimiento común sin duplicación de parsers.
- **Aceptación:** fixture de fuente autorizada se utiliza en la vista constitutional mediante revisión/hash/offsets verificables, no se convierte en norma automáticamente, no se pierde al deduplicar train; otra fuente con autorización exclusivamente de entrenamiento no aparece en constitutional. Artefactos conocimiento, entrenamiento y evaluación conservan grupos y restricciones; no se ejecutan LLMs, entrenamiento u OCR. El consumidor de CAI puede leer exactamente el texto del bloque, no solo el JSONL aplanado. Registro/snapshots básicos disponibles desde lote 02/05; este lote termina la especialización de vistas.

**Lote 27 — Benchmarks y hardening**
- [ ] Corpus de referencia multiformato autorizado, pruebas de seguridad y regresión, métricas CER/WER/layout/dedup/perfiles, benchmarks motores PDF, límites y documentación pública.
- **Aceptación:** informe reproducible con hardware/config/dataset/versiones, casos fallidos visibles, configuración predeterminada seleccionada por evidencia; no publicitar precisión universal.

**Lote 28 — Escalabilidad y formatos avanzados (opcional)**
- [ ] Exportador Parquet, sharding optimizado e integración DataTrove si el volumen lo justifica; evaluar DOC legado, LaTeX, PPTX, MOBI/AZW sin DRM y backends extra por demanda.
- **Aceptación:** núcleo sigue liviano e importable sin extras, schema preservado, resultados equivalentes en fixtures de escalabilidad; licencias y costes documentados.

## 19. Definición global de terminado

- [ ] API de `mason.data` y, cuando exista runner, Task API común, permiten ingestar, extraer, reconstruir, validar, curar y exportar formatos iniciales sin servicios remotos, OCR ni importación de modelos.
- [ ] No existe fallback OCR ni reconocimiento visual de texto; los documentos sin texto recuperable no llegan al corpus. El sistema rechaza configuraciones o adaptadores OCR conocidos, y los tests verifican que no se invocan.
- [ ] Cada documento tiene trazabilidad, estado y diagnóstico cuando aplica; archivos originales nunca modificados.
- [ ] Casos CID recuperables comprobados mediante fixtures; casos ambiguos/irrecuperables rechazados, no inventados.
- [ ] JSONL versionado como formato de corpus, TXT/Markdown disponibles, límites documentales preservados y metadatos fuera del tokenizer; snapshots de DocumentIR, fuentes revisionadas y manifests de `knowledge`, `constitutional_sources` y `training_corpus` separados, permisos y spans verificables.
- [ ] Filtros y umbrales configurables, deduplicación y descontaminación medibles, splits por grupos sin leakage de duplicados conocidos.
- [ ] Pipeline reproducible, incremental y reanudable; documentación de recursos, rendimiento, limitaciones, dependencias/licencias y políticas de datos.
- [ ] Pruebas de regresión, seguridad, ausencia de OCR e interoperabilidad con los consumidores pasan; APIs futuras no se presentan como implementadas; integración con tracker/Task API cuando exista, sin alterar comandos de modelo. Contratos permiten entrenamiento general o especializado, generación sintética y CAI, sin confundir autoridad normativa, permisos y calidad del contenido.

## 20. Decisiones abiertas y límites explícitos

1. Fork inspeccionado: MIT, Python >=3.13, paquete `mason`. Task API y tracker descritos pero no implementados en árbol observado; decidir la mínima interfaz compartida y backend de persistencia real. Configuración YAML propuesta y empaquetado de extras para mantener liviana la curaduría; una reestructuración de dependencias globales no es parte automática de este subsistema.
2. Orden óptimo de backends PDF, thresholds, límites y perfiles: calibrar, no asumir que esta propuesta es un benchmark.
3. Política de admisión de parciales, permisos desconocidos, PII, idiomas, retención, bibliografías y contenido auxiliar: configurable; valores conservadores hasta que el mantenedor los confirme.
4. TXT vs Markdown en el campo textual: ambas salidas, default inicial `plain`; JSONL como contenedor canónico de corpus. Para CAI se requiere DocumentIR revisionado, no elegir un formato aplanado como única fuente. La calidad de formatos de entrenamiento se evalúa por experimento.
5. Una extracción puede parecer lingüísticamente válida y aun así ser incorrecta. La detección no garantiza exactitud en todos los documentos. CMap/fuentes y lectura compleja pueden ser inherentemente ambiguos. No afirmar recuperación universal.
6. OCR es un requisito negativo **no negociable y no una decisión pendiente**. No implementar OCR ahora ni preparar una ruta para activarlo posteriormente; si solo existen imágenes, curvas o glifos sin correspondencia textual verificable, descartar el contenido o ponerlo en cuarentena. Se admite leer una capa textual ya presente en el archivo como texto, nunca ejecutar OCR para crearla. Si la capa existente es de mala calidad, tampoco intentar corregirla mediante OCR.
