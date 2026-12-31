# CORPUS-26 · Conocimiento y fuentes constitucionales

Las dos vistas son opcionales y locales. Se construyen sobre revisiones de DocumentIR. El pipeline evalúa cada copia con su propio registro de fuente. Una copia puede representar el texto en entrenamiento y otra conservarse con su revisión y procedencia constitucionales. Las vistas documentales conservan todas las revisiones elegibles de la ejecución, incluidas las que no fueron elegidas como representantes de entrenamiento.

## Configuración

Integrar en la configuración YAML del proyecto. Se pueden activar por separado.

```yaml
data_curation:
  views:
    document_ir: {enabled: true}
    training_corpus: {enabled: false}
    knowledge: {enabled: true}
    constitutional_sources: {enabled: true}
```

| Vista | Permiso explícito en SourceRecord | Alcance |
|---|---|---|
| `knowledge` | `knowledge` | Contexto por hoja e intervalo Unicode con evidencia y partición |
| `constitutional_sources` | `constitutional_sources` | Revisión documental completa para lectura y revisión humana |
| `training_corpus` | `training` | Registros elegidos por la política de corpus |

Para las vistas documentales se exige origen aceptado, referencia exacta sin ambigüedad, calidad técnica aceptada, documento completo con texto en todas las hojas y procedencia de una única fuente y revisión. Varios localizadores de la misma fuente son admisibles. Una restricción de privacidad para una finalidad solo bloquea esa finalidad. Un rechazo o cuarentena anterior al snapshot impide todas las vistas. Las licencias y los permisos actuales los gestiona el proyecto.

La activación de una vista documental conserva las copias binarias por separado y activa los grupos de [CORPUS-24](splits.md), también en ausencia de entrenamiento. Por defecto mantiene las particiones explícitas y los nulos. Si el grupo está reservado, coincide con el catálogo protegido o carece de cobertura, se retiene de conocimiento y entrenamiento. Una fuente constitucional autorizada puede seguir disponible para revisión con la exclusión registrada. Una partición `test` sin exclusión permite contexto local autorizado y conserva la restricción del derivado. La vista por sí sola no habilita entrenamiento, evaluación, transmisión remota ni autoridad normativa.

## Contrato de confianza

El operador de curaduría verifica el directorio completo en un entorno autorizado y entrega al servicio local el informe de confianza. El lector fija su digest al crearse y comprueba la identidad de la ejecución y los hashes de los manifiestos al acceder. El registro vigente se consulta por proyecto, fuente y revisión antes de abrir el snapshot solicitado. El servicio debe resolver la autorización **vigente para esa revisión**, incluidas las revocaciones posteriores. Puede devolver `None` para denegar. Un registro distinto al original, incluso por cambios de licencia o permisos, exige una nueva revisión de acceso. Una excepción del registro deniega sin copiar su mensaje.

```python
from mason.data import verify_run
from mason.data.views import KnowledgeReader
from mason.constitution.sources.curated import ManifestReader

report = verify_run(run_dir, storage_root)
project_id = config.project.id

def current_source(project, source_id, source_revision):
    return authorized_sources.get((project, source_id, source_revision))

knowledge = KnowledgeReader(run_dir, storage_root, report, project_id, current_source)
constitution = ManifestReader(run_dir, storage_root, report, project_id, current_source)
```

En este ejemplo `authorized_sources` es un registro mantenido por el proyecto. Actualizarlo o retirar sus entradas en cuanto cambie el acceso. Un diccionario histórico congelado no detecta revocaciones. El servicio necesita acceso local al almacenamiento restringido. Conservar informes confiables y proteger la escritura de registros y artefactos. La integridad por digest no autentica al operador. No entregar acceso al sistema de archivos a consumidores que solo pueden ver fragmentos. Esta API no implementa aislamiento de procesos ni autenticación multiusuario.

## Consultar conocimiento

Obtener el par exacto de documento y revisión desde la selección autorizada. `blocks` devuelve tuplas de ID de hoja y longitud en puntos de código. Los intervalos empiezan en cero y excluyen el extremo derecho. La longitud debe ser de 1 a 4096 puntos de código, sin cruzar hojas.

```python
block_id, size = knowledge.blocks(document_id, revision_id)[0]
context = knowledge.read(document_id, revision_id, block_id, 0, min(size, 4096))
text, span = context.text, context.span
lineage = knowledge.lineage([context])
```

El texto exacto se devuelve por separado. El `EvidenceSpan` conserva su hash, offsets, cobertura, revisión, página, sección y localizador cuando existen. No se inventa página para TXT. Otra revisión requiere otro anclaje. Las consultas verifican el snapshot y la procedencia. Una revocación bloquea las lecturas posteriores, sin poder retirar copias ya entregadas.

Para un ejemplo derivado, pasar **todos** sus contextos a `knowledge.lineage(contexts)`. Se vuelven a comprobar y se devuelven todos los grupos y particiones, incluidos los nulos. El control adicional `knowledge.lineage(contexts, for_training=True)` exige permisos actuales para ambas finalidades, una entrega de entrenamiento enlazada y que cada revisión figure en ella con `split=train`. Una fuente de prueba, una mezcla incompatible, una copia excluida o una partición nula bloquean ese uso. El consumidor sigue siendo responsable de declarar todos los insumos y comprobar los derechos y la descontaminación del producto derivado. No se genera ni entrena ningún modelo aquí.

## Fuentes constitucionales

```python
document = constitution.get_document(project_id, document_id, revision_id)
```

El adaptador devuelve la revisión completa por el puerto `DocumentReader`. Para registrar y verificar una cita, consultar el [puente de fuentes constitucionales](../constitution/sources.md). La vista no registra ni ratifica fuentes por sí sola. La clasificación de su autoridad, las decisiones sobre excepciones y la aprobación permanecen separadas.

## Artefactos y auditoría

Las ejecuciones con estas vistas usan el informe 1.3. Si se activa [similitud](similarity.md), el informe 1.4 conserva esta estructura como versión base. DocumentIR y el corpus, si se habilita, usan manifiestos 1.2 con el digest de particiones. Sin corpus, la evidencia de grupos se guarda en `purpose_views.partition` del informe restringido. Con corpus se reutiliza su evidencia. Los formatos históricos se conservan si se omiten las vistas nuevas. Leer un informe histórico no crea permisos de vista.

| Ruta dentro de la ejecución | Contenido |
|---|---|
| `artifacts/knowledge/manifest.json` | Referencias de conocimiento con tipo, finalidad y esquema 1.0 |
| `artifacts/constitutional_sources/manifest.json` | Referencias constitucionales con esquema 1.0 |
| `reports/run.json` | `purpose_views.manifests` enlaza cada vista por hash y cuenta inclusiones y exclusiones sobre las rutas descubiertas |
| `reports/documents.jsonl` | Recibo `VIEW_ELIGIBILITY` por snapshot con digest de fuente, finalidades, cobertura y motivos. Las rutas sin snapshot conservan el motivo de ingestión, extracción o filtro |

Los manifiestos de vista guardan referencias y restricciones sin duplicar el texto. Los identificadores y las huellas siguen siendo metadatos sensibles. Para inspección interna, `mason.data.reports.view_manifests.load_view_manifest(path, project_id=..., purpose=...)` analiza estructura y referencias. Usar `verify_run` para cotejar selección, recibos, grupos y archivos. Es una verificación histórica sin consulta al registro vivo. El acceso al texto exige el lector de la finalidad correcta. Las entregas con `execution` incluyen estas vistas en la publicación atómica de [CORPUS-25](execution.md).
