# Puente de fuentes constitucionales

`mason.constitution.sources` conecta metadatos de CAI-02 con un lector de revisiones documentales. `ingest_text` lee bytes UTF-8 de TXT o Markdown, comprueba el hash original y deriva una revisión estable; no modifica el archivo. Otros formatos requieren un adaptador de curaduría y producen `CURATION_ADAPTER_REQUIRED`. No hay OCR ni extracción PDF.

`register` guarda fuente y revisión en una transacción CAS; `commit_span` verifica y guarda un span mediante CAS. El texto y su retención son responsabilidad del llamador: el repositorio guarda referencias y metadatos, no bloques. El lector debe recuperar exactamente la revisión y proyecto solicitados y preservar su contenido, cobertura y localizadores. Para UTF-8 local se comprueba también el hash del texto completo; otros lectores son una frontera de confianza y deben garantizar que su representación corresponde al digest de revisión. El lector opcional `mason.constitution.sources.curated.SnapshotReader(store, source, snapshot)` usa la referencia exacta del manifiesto DocumentIR y comprueba los hashes en cada lectura. Requiere fuente aceptada con permiso constitucional y procedencia única. Ver también [selección](../data/selection.md).

La verificación exige permiso explícito para `constitutional_sources`, estado aceptable, documento completo y coincidencia de fuente, revisión, bloque, offsets Unicode y hash del extracto. La presencia de permisos diferentes en cualquier revisión de una misma fuente bloquea conservadoramente nuevas verificaciones hasta disponer de una política de revocación y vigencia. La autorización local no implica permiso remoto ni autoridad normativa. El inventario refleja las hojas, sin duplicar el texto de los padres, y marca documentos parciales o sin texto para revisión. El adaptador documental debe informar la cobertura de forma veraz.

Los spans históricos dependen de la disponibilidad y autorización del lector. No se busca texto parecido ni se reancla. El diseño futuro de revisión humana, permisos temporales y retención queda fuera de este puente.

## Selección multifuente de CORPUS-26

El adaptador `mason.constitution.sources.curated.ManifestReader` implementa `DocumentReader` para la vista `constitutional_sources`. Utilizar un informe verificado de la ejecución y un registro actualizado por el proyecto según [el contrato de las vistas](../data/views.md). Cada consulta busca una sola pareja de documento y revisión. Comprueba la autorización actual antes de delegar en `SnapshotReader`. El lector de una referencia sigue disponible para los flujos existentes.

```python
from mason.constitution.sources import register, verify_span
from mason.constitution.sources.curated import ManifestReader

reader = ManifestReader(run_dir, storage_root, report, project_id, current_source)
doc = reader.get_document(project_id, document_id, revision_id)
source = current_source(project_id, doc.revision.source_id, doc.revision.source_revision)
state = register(repo, source, doc, expected_revision=state.revision)
excerpt = verify_span(repo, reader, project_id, span)
```

Seleccionar manualmente la fuente que se quiera registrar. El ejemplo presupone una fuente aún vigente y un span construido sobre la revisión exacta. El repositorio conserva su comprobación del historial de permisos. Una revisión retirada se deniega aunque sus bytes sigan en el almacén. El adaptador consume la capa textual ya extraída de un PDF, con página y localizador, sin ejecutar OCR ni abrir casos reservados de evaluación. No cambia el esquema de persistencia ni asigna autoridad normativa.
