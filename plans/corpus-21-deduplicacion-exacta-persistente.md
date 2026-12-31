# CORPUS-21 — Deduplicación exacta y selección por finalidad

**Estado** · Implementado en el árbol local. Índice SQLite opcional por proyecto y decisiones históricas por finalidad.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§10.1, 12.2, 14–15 y §18, lote 21.

**Planes relacionados** · [CORPUS-20](corpus-20-perfiles-idioma-calidad.md) · [CORPUS-23](corpus-23-privacidad-filtros-licencias.md) · [CORPUS-24](corpus-24-descontaminacion-particiones-grupos.md) · [CORPUS-25](corpus-25-ejecucion-reanudacion-reportes.md) · [CORPUS-26](corpus-26-vistas-finalidad-interoperabilidad.md)

## Objetivo y contratos existentes

Conservar la identidad de cada fuente y seleccionar una sola copia elegible por contenido y finalidad dentro de cada ejecución. Reutilizar el trabajo de comparación entre ejecuciones sin arrastrar autorizaciones previas.

En `mason/data/ingestion/scanner.py` el inventario agrupa bytes idénticos. En `mason/data/pipelines/txt.py`, `_representatives` elige una ruta y `_publish` selecciona entre snapshots por partición explícita y ruta, con otra candidata si la primera excede el límite. `content_key` en `mason/data/selection.py` calcula `plain-nfc-1` sobre la vista TXT. La selección se reconstruye en memoria y `_verify_selection` comprueba los recibos `CONTENT_IDENTITY` y `DUPLICATE_CONTENT`. Un alias binario puede quedar sin snapshot propio. Esto importa cuando dos copias tienen permisos distintos.

**Dependencias** · Puede empezar de inmediato. Entrega identidades a CORPUS-22 y 24 y candidatos por finalidad a 26. Acordar con 23 qué información puede persistir y con 25 cuándo confirmar una ejecución.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Ampliar | `mason/data/selection.py` | Política versionada de comparación y orden total de candidatos por vista. |
| Crear | `mason/data/identity_index.py` | Puerto de índice, implementación local transaccional y reconstrucción. |
| Adaptar | `mason/data/pipelines/txt.py`, `mason/data/sources/store.py` | Separar ahorro de extracción, identidad documental y elegibilidad. Mantener los snapshots inmutables. |
| Ampliar | `mason/data/config.py`, `mason/data/reports/manifests.py`, `mason/data/reports/run_report.py` | Identidad de política, recibos de origen y verificación independiente. |
| Añadir | `tests/data/test_identity_index.py`, `docs/data/selection.md` | Pruebas de persistencia, recuperación y compatibilidad. |

## Contrato propuesto

- Una ocurrencia conserva proyecto, fuente y revisión, documento y revisión, hash de bytes, hash del snapshot si existe, formato y política de comparación. Separar la tabla de ocurrencias de la decisión por ejecución y finalidad. Las huellas son datos restringidos del proyecto.
- Conservar `plain-nfc-1` para resultados históricos. Para una política nueva, codificar límites de bloques de forma inequívoca y documentar qué equivalencias admite entre formatos. No modificar la vista exportada para obtener coincidencias.
- Un hash recupera candidatos. Verificar la igualdad de la representación canónica antes de consolidar. Una revisión anterior fuera del inventario actual nunca desplaza a una fuente presente.
- Aplicar estado, privacidad, licencia, permiso, calidad y partición antes de elegir. Priorizar integridad y calidad técnica verificable, preservar las asignaciones explícitas y desempatar con identificadores estables. No emplear puntuaciones sin calibrar ni heredar permisos de otra copia.

## Pasos ordenados

1. Fijar pruebas del comportamiento actual, incluidos duplicados por BOM, distinta representación Unicode y tamaño máximo de registro.
2. Evaluar si existe almacenamiento común con transacciones y aislamiento por proyecto. En esta base proponer `sqlite3` con versión de esquema, índices por proyecto, política y huella, y una restricción de unicidad por ocurrencia. Probar apertura concurrente y actualización desde un índice vacío.
3. Conservar todos los registros de origen antes de reducir alias. Si difieren el formato, el extractor o la identidad requerida para evidencia, materializar la revisión correcta. Nunca cambiar el ID de una referencia existente para reutilizarla.
4. Preparar las decisiones por vista. Enlazar cada duplicado con el representante realmente publicado y su motivo. Registrar candidatos descartados y fallos de exportación sin perder el resto del grupo.
5. Confirmar el índice solo tras verificar los artefactos. Una interrupción deja datos provisionales recuperables o descartables. Permitir reconstrucción desde manifiestos y snapshots accesibles. La ausencia del índice no invalida una entrega histórica verificable.
6. Documentar migración, coste y operaciones de reconstrucción. Mantener el modo actual cuando la persistencia esté deshabilitada.

## Pruebas y aceptación

- [ ] Un PDF textual y un TXT equivalentes producen una fila bajo la política declarada. Cambiar una cifra conserva dos filas. Probar separadores, espacios internos y una colisión simulada en el índice.
- [ ] Dos copias idénticas con permisos exclusivos de entrenamiento y Constitución siguen disponibles para su finalidad aunque cambie el orden de rutas. Revocar una autorización cambia la siguiente selección sin alterar la historia.
- [ ] Repetir, interrumpir y reconstruir el índice produce la misma selección. Un proyecto no observa huellas ni decisiones de otro. Un recibo alterado falla en `verify_run`.
- [ ] Medir tiempo, memoria, tamaño de índice y aciertos en dos pasadas. Ejecutar `.venv/bin/python -m unittest discover -s tests/data` y `git diff --check`.

## Riesgos y decisiones al implementar

Una comparación demasiado permisiva puede fundir ediciones. Versionar cualquier cambio de equivalencia y conservar ejemplos negativos. Antes de activar persistencia por defecto, decidir ubicación, plazo de conservación y tratamiento de huellas tras revocación. La similitud y los fragmentos pertenecen a CORPUS-22.

## Resultado del incremento

El índice se activa con `data_curation.identity_index`. Se mantiene la política canónica `plain-nfc-1` y se compara el texto directamente antes de fusionar coincidencias. Cada copia binaria admisible se evalúa por separado en este modo. Se conservan las restricciones de identidad de DocumentIR y no se transfieren permisos. El índice registra las candidaturas de cada finalidad y el representante publicado para entrenamiento. Las vistas de acceso de CORPUS-26 siguen pendientes.

La reconstrucción lee ejecuciones verificadas con recibos. La clave de reutilización es el hash del snapshot junto a la política. No se suprime contenido por su presencia en otra ejecución. Ver `docs/data/selection.md`, `tests/data/test_identity_index.py` y `tests/data/identity_benchmark.py`. La medición sintética de seis fuentes y tres textos distintos obtuvo cero aciertos en frío y seis en la segunda pasada. No establece objetivos de rendimiento.
