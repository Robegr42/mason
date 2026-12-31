# Selección y reanudación local

## Particiones y duplicados

El inventario reconoce copias binarias. Este apartado describe la ruta predeterminada sin índice persistente. Para elegir la ruta que se procesa, el pipeline prioriza un registro válido, licencia admisible, permiso de entrenamiento cuando se pide esa vista, partición explícita y por último ruta. No transfiere permisos. El informe conserva las rutas de los alias.

Antes de escribir los registros de entrenamiento, el pipeline verifica que cada grupo explícito y cada identidad textual tengan como máximo una partición concreta. Un conflicto produce `SPLIT_CONFLICT` y cancela la publicación. La comprobación es transitiva. Una copia sin partición que conecte dos grupos también puede revelar un conflicto. Un valor nulo sigue sin asignación. La verificación de manifiestos aplica esta comprobación a los registros exportados, incluidos los históricos.

La huella `plain-nfc-1` usa la vista TXT del snapshot, NFC, finales de línea LF y omite los saltos finales. Conserva mayúsculas, puntuación y espacios internos. El índice en memoria se calcula por ejecución y queda registrado en los diagnósticos de selección de `reports/documents.jsonl`. Cada representante tiene un recibo `CONTENT_IDENTITY`. Al verificar, se recalculan las huellas de los snapshots y se comprueban los enlaces de duplicados. Se admiten los informes históricos sin estos recibos. Cada conjunto de candidatos con la misma huella genera un representante. Tienen preferencia las particiones explícitas y después la primera ruta. Si una copia excede el límite de bytes del registro se prueba la siguiente candidata. Los duplicados conservan sus snapshots y reciben `DUPLICATE_CONTENT` con huella y ruta del representante. Las copias binarias ya identificadas como alias comparten la extracción. Esta ruta predeterminada no busca similitudes ni asigna particiones automáticamente. Para las exclusiones exactas y el reparto optativo ver [CORPUS-24](splits.md). Para pares cercanos, fragmentos y grupos por similitud consultar [CORPUS-22](similarity.md).

## Configuración opcional

Añadir a la sección existente del YAML, conservando las vistas del proyecto.

```yaml
data_curation:
  identity_index: true
  checkpoints: true
  privacy:
    exclude_emails: true
    exclude_secrets: true
    allowed_licenses: ["CC0-1.0", "CC-BY-4.0"]
```

La lista de ejemplo no implica una recomendación jurídica. Consultar [privacidad y retención](privacy.md) para acciones, revisiones y compatibilidad.

## CORPUS-21 · Índice persistente opcional

Con `identity_index: true` se evalúa cada ruta admisible con su propio registro y revisión, incluso para copias binarias. Esto puede aumentar la extracción y el número de snapshots. Se mantienen los requisitos de ID documental único por ejecución, estado aceptado y permisos explícitos. La vista de entrenamiento sigue emitiendo una sola copia por texto equivalente. Tras filtrar por calidad, permiso y privacidad, se prioriza la partición explícita y se desempata por fuente, revisión, documento y ruta. Una coincidencia de huella entre dos textos distintos cancela la publicación antes de consolidarlos.

Cada snapshot genera un diagnóstico `INDEX_OCCURRENCE` que registra huella, formato, digest del registro de origen y finalidades elegibles. La base SQLite de esquema 1 se guarda en `sources/projects/<id>/identities.sqlite3`. Las identidades se consultan por política y hash de snapshot. Se guardan por separado las ocurrencias y las decisiones históricas para cada ejecución y finalidad. No se guarda el texto en SQLite. El archivo contiene metadatos restringidos y requiere protección local.

El índice reutiliza huellas y no reutiliza decisiones ni concede acceso. Cada ejecución selecciona solo entre las entradas actuales. La calidad técnica bloqueante y las revisiones pendientes excluyen candidaturas. Para entrenamiento manda el resultado real de exportación. Las demás finalidades desempatan por identidad estable. Los IDs históricos no son manifiestos de acceso ni sustituyen la comprobación actual de permisos. Las copias constitucionales conservan referencias independientes.

```python
from mason.data.identity_index import IdentityIndex

index = IdentityIndex(config.project.storage_root, config.project.id)
selected = index.representatives(result.run_id, "training")
hits = result.identity_hits
restored = index.rebuild(result.run_dir)
```

La confirmación de ocurrencias y decisiones se realiza en una única transacción después de verificar los artefactos. La misma ejecución puede reconstruirse varias veces. Un mismo ID con otro informe se rechaza. Si falla la confirmación final, el directorio verificado permanece disponible para reconstrucción. Para recuperar un índice perdido, ejecutar `rebuild` sobre cada directorio verificado que se quiera conservar. La reconstrucción necesita los snapshots originales y los recibos del modo indexado. No deduce permisos de entregas anteriores sin recibos. La verificación ordinaria nunca requiere SQLite ni confía en una huella guardada sin contrastarla con el snapshot.

Usar `.venv/bin/python -m tests.data.identity_benchmark` para comparar dos pasadas sintéticas. El resultado informa tiempo total, memoria de Python, tamaño de SQLite, aceptados y aciertos de identidad. Los aciertos evitan recalcular la huella durante la selección. La verificación final vuelve a calcularla. La caché de extracción es una opción independiente.

## Reintento y lectores

Con `checkpoints: true` y sin `execution`, repetir la llamada tras una interrupción. Si quedó un directorio de ejecución, usar otro `run_id`. La caché local guarda referencias por proyecto en `sources/projects/<id>/checkpoints`. La clave incluye la ruta, registro de fuente con hash y permisos, configuración efectiva, versión de política y versiones de pypdf y markdown-it-py. Solo reutiliza extracciones completas que alcanzaron la escritura del snapshot. La reparación pendiente y las configuraciones con motores PDF alternativos no se reutilizan. La política `local-extraction-2` también verifica la identidad del código y el runtime e invalida claves anteriores. El almacén local debe ser confiable.

Se comprueban los bytes actuales y el snapshot y se vuelven a ejecutar normalización, calidad, privacidad, selección y escritura del corpus. Para recuperar segmentos confirmados con el mismo ID usar [CORPUS-25](execution.md). No hay borrado automático de snapshots o recibos.

Para las vistas con permisos vigentes ver [CORPUS-26](views.md). Para una referencia constitucional individual, usar `SnapshotReader(store, source, snapshot)` de `mason.constitution.sources.curated` y pedir `get_document(project_id, document_id, revision_id)`. El lector maneja una sola referencia autorizada. Usar `register` y `verify_span` para validar la evidencia contra el repositorio y el historial de permisos. El lector no registra ni ratifica nada por sí solo.

## Comprobación local

```bash
# Ejecutar pruebas y comparar las dos políticas sobre cinco ejemplos generados
.venv/bin/python -m unittest discover -s tests/data
.venv/bin/python -m tests.data.curation_benchmark
```

El segundo comando mide distancia de edición por carácter y por palabra tras normalizar espacios. Compara layout con layout más estructura y falla si la segunda vista difiere de la referencia sintética. No estima precisión en documentos reales.

Para la evaluación multiformato, los controles de regresión y la medición de recursos consultar [CORPUS-27](benchmarks.md).
