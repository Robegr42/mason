# Selección y reanudación local

## Particiones y duplicados

El inventario reconoce copias binarias. Para elegir la ruta que se procesa, el pipeline prioriza un registro válido, licencia admisible, permiso de entrenamiento cuando se pide esa vista, partición explícita y por último ruta. No transfiere permisos. El informe conserva las rutas de los alias.

Antes de escribir los registros de entrenamiento, el pipeline verifica que cada grupo explícito y cada identidad textual tengan como máximo una partición concreta. Un conflicto produce `SPLIT_CONFLICT` y cancela la publicación. La comprobación es transitiva. Una copia sin partición que conecte dos grupos también puede revelar un conflicto. Un valor nulo sigue sin asignación. La verificación de manifiestos aplica esta comprobación a los registros exportados, incluidos los históricos.

La huella `plain-nfc-1` usa la vista TXT del snapshot, NFC, finales de línea LF y omite los saltos finales. Conserva mayúsculas, puntuación y espacios internos. El índice en memoria se calcula por ejecución y queda registrado en los diagnósticos de selección de `reports/documents.jsonl`. Cada representante tiene un recibo `CONTENT_IDENTITY`. Al verificar, se recalculan las huellas de los snapshots y se comprueban los enlaces de duplicados. Se admiten los informes históricos sin estos recibos. Cada conjunto de candidatos con la misma huella genera un representante. Tienen preferencia las particiones explícitas y después la primera ruta. Si una copia excede el límite de bytes del registro se prueba la siguiente candidata. Los duplicados conservan sus snapshots y reciben `DUPLICATE_CONTENT` con huella y ruta del representante. Las copias binarias ya identificadas como alias comparten la extracción. No hay búsqueda por similitud, comparación entre ejecuciones ni asignación automática de particiones.

## Configuración opcional

Añadir a la sección existente del YAML, conservando las vistas del proyecto.

```yaml
data_curation:
  checkpoints: true
  privacy:
    exclude_emails: true
    exclude_secrets: true
    allowed_licenses: ["CC0-1.0", "CC-BY-4.0"]
```

La ausencia de `privacy` conserva el comportamiento previo. Con `privacy: {}` se activan los dos detectores. La lista de licencias es opcional y exige coincidencia literal si aparece. En ese caso, la ausencia de licencia también excluye la fuente. La lista de ejemplo no representa una decisión jurídica ni concede permisos.

Los detectores revisan el texto de las hojas extraídas y normalizadas y la vista seleccionada antes de guardar snapshots nuevos. Buscan correos, cabeceras de claves privadas y asignaciones simples de credenciales. Los motivos de exclusión no contienen el fragmento. Estas reglas pueden equivocarse y no cubren todas las formas de datos personales o secretos. No limpian rutas, metadatos, originales ni archivos de corridas anteriores. Usar nombres de archivo sin datos sensibles y controlar el acceso al almacenamiento.

## Reintento y lectores

Con `checkpoints: true`, repetir la llamada tras una interrupción. Si quedó un directorio de ejecución, usar otro `run_id`. La caché local guarda referencias por proyecto en `sources/projects/<id>/checkpoints`. La clave incluye la ruta, registro de fuente con hash y permisos, configuración efectiva, versión de política y versiones de pypdf y markdown-it-py. Solo reutiliza extracciones completas que alcanzaron la escritura del snapshot. La reparación pendiente y las configuraciones con motores PDF alternativos no se reutilizan. Al modificar extractores, versionar la política de checkpoints. El almacén local debe ser confiable.

Se comprueban los bytes actuales y el snapshot y se vuelven a ejecutar normalización, calidad, privacidad, selección y escritura del corpus. El mecanismo no reanuda una escritura parcial de JSONL. No hay borrado automático de snapshots o recibos.

Para Constitución, usar `SnapshotReader(store, source, snapshot)` de `mason.constitution.sources.curated` y pedir `get_document(project_id, document_id, revision_id)`. El lector maneja una sola referencia autorizada. Usar `register` y `verify_span` para validar la evidencia contra el repositorio y el historial de permisos. El lector no registra ni ratifica nada por sí solo.

## Comprobación local

```bash
# Ejecutar pruebas y comparar las dos políticas sobre cinco ejemplos generados
.venv/bin/python -m unittest discover -s tests/data
.venv/bin/python -m tests.data.curation_benchmark
```

El segundo comando mide distancia de edición por carácter y por palabra tras normalizar espacios. Compara layout con layout más estructura y falla si la segunda vista difiere de la referencia sintética. No estima precisión en documentos reales.
