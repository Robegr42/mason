# CORPUS-24 · Exclusiones exactas y particiones

La opción `data_curation.split_policy` exige habilitar el corpus o una de las [vistas de CORPUS-26](views.md). En ausencia de esas vistas adicionales, omitir la opción conserva los manifiestos y las asignaciones anteriores. Un mapa vacío activa grupos verificables con asignación explícita. Sin catálogo, el resultado de detección es `disabled`. No se infiere entrenamiento de una partición nula.

## Catálogo local restringido

En el entorno de evaluación autorizado, crear el catálogo a partir de textos ya autorizados para calcular huellas de exclusión. El ejemplo usa material sintético.

```python
from mason.data.decontamination import register_catalog

digest = register_catalog(config.project.storage_root, config.project.id, "fixture-v1",
                          ["Pasaje sintético reservado."], authorized=True)
```

El resultado es la referencia SHA-256 del conjunto congelado. Para proteger varios benchmarks, incluir sus entradas en el mismo catálogo y versionar cada cambio. Se requiere autorización afirmativa del operador. No se abren datasets de Constitución ni se adquieren derechos de uso. Restringir el acceso a `sources/projects/<id>/protected/`, los manifiestos y los informes. Una huella de texto predecible es sensible. La comprobación de integridad no autentica al autor. Conservar la referencia original de confianza.

Añadir al YAML existente, sustituyendo el marcador por el digest anterior. Para limitarse a la exclusión exacta, omitir tanto la semilla como los porcentajes. Son opciones de proyecto y los números ilustran la sintaxis.

```yaml
data_curation:
  split_policy:
    catalog_sha256: "<digest autorizado>"
    seed: "experimento-1"
    percentages: {train: 80, validation: 10, test: 10}
```

Se verifican proyecto, finalidad de exclusión, autorización, versión de política e integridad antes de extraer y al verificar. Un catálogo solicitado ausente o incompatible cancela la operación. El catálogo almacena huellas por proyecto y unidad, sin texto reservado. La ruta `plain-nfc-lines-12-1` compara la vista TXT normalizada a NFC y LF, sin BOM inicial ni saltos finales. Comprueba documento completo, líneas no vacías como párrafos y ventanas de doce tokens separados por espacio en blanco. Respeta puntuación y mayúsculas. Un salto interno puede impedir una coincidencia corta. Las ventanas igualan espacios entre tokens. Textos comunes pueden generar exclusiones conservadoras. Para proteger ediciones aproximadas, activar la ruta adicional de [CORPUS-22](similarity.md) y registrar las huellas autorizadas compatibles.

Límites por documento de cuatro millones de caracteres y 250 000 unidades inspeccionadas. El registro limita el conjunto a 250 000 unidades antes de deduplicar y 64 millones de caracteres sumados entre unidades. Un documento sin cobertura suficiente bloquea su grupo. Una coincidencia de cualquier miembro excluye el grupo entero de la vista de corpus. Los snapshots autorizados para almacenamiento local pueden permanecer en DocumentIR. El informe de selección registra motivos sin copiar pasajes del catálogo. Los diagnósticos de cobertura distinguen los miembros sin snapshot, la comprobación desactivada, los límites, las coincidencias y las consultas completadas. Ningún resultado certifica ausencia de contaminación.

## Restricciones y consumo

```python
from mason.data import SplitAssignment, run_pipeline
from mason.data.splits import training_groups

assignments = {
    "libro.txt": SplitAssignment("test", "obra-1"),
    "parte.txt": SplitAssignment(parents=("documento-libro",)),
    "pendiente.txt": SplitAssignment(reserved=True),
}
result = run_pipeline(config, run_id="lote-1", sources=sources, splits=assignments)
# Antes de combinar revisiones, validar además los permisos vigentes de cada insumo.
groups = training_groups(result.run_dir, config.project.storage_root, revisions)
```

Los padres se expresan con los `document_id` de entradas del mismo inventario. Cada copia se procesa con sus propios permisos. Los grupos se cierran transitivamente por fuente, documento, padres, grupo explícito, bytes y contenido exacto antes de elegir representantes. Una asignación incompatible produce `SPLIT_CONFLICT`. Una reserva explícita retira todo su grupo. Un padre ausente invalida el reparto. Una entrada vinculada sin snapshot retiene el grupo por cobertura insuficiente. El modo explícito conserva los nulos y el automático respeta restricciones concretas y reparte los grupos libres por hash de semilla y componente. Los porcentajes enteros deben sumar 100. El reparto no garantiza tamaños exactos.

El ID de grupo depende del proyecto y de los IDs documentales ordenados. Añadir miembros o unir componentes cambia su identidad y puede cambiar el reparto. Para congelar particiones entre ejecuciones aportar las restricciones anteriores de forma explícita. No se resuelven fusiones históricas automáticamente.

Los manifiestos y el informe usan esquema 1.2. El JSONL reutiliza los registros 1.2, sus referencias, `split` y `split_group_id`. El manifiesto de DocumentIR fija el digest de la evidencia de partición. El de entrenamiento contiene `split_policy.evidence` con insumos seudonimizados, decisiones por revisión y resumen de publicaciones. `text_bytes` mide la vista canónica UTF-8 y `deviation_x100` expresa cien veces la diferencia entre documentos publicados y objetivo. Los tamaños reales de las vistas están en los shards. El verificador reconstruye componentes y coincidencias desde snapshots y catálogo y coteja el conjunto exportado.

`training_groups` exige una o más revisiones publicadas de entrenamiento de la misma ejecución y devuelve todos los grupos que debe heredar el derivado. Rechaza entradas nulas, excluidas, de validación o de prueba y mezclas con ellas. El consumidor sigue siendo responsable de declarar todos los padres y comprobar los permisos actuales. El lector de [CORPUS-26](views.md) añade controles de acceso vigente y herencia de contextos.
