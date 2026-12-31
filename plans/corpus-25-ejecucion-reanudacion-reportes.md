# CORPUS-25 — Ejecución robusta, caché y reportes verificables

**Estado** · Recuperación local opt-in en Linux. Sin activación predeterminada del paralelismo ni tracker externo.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§12.2, 13.2, 14–16 y §18, lote 25.

**Planes relacionados** · [CORPUS-21](corpus-21-deduplicacion-exacta-persistente.md) · [CORPUS-23](corpus-23-privacidad-filtros-licencias.md) · [CORPUS-24](corpus-24-descontaminacion-particiones-grupos.md) · [CORPUS-28](corpus-28-escalabilidad-formatos-avanzados.md)

## Objetivo y contratos existentes

Retomar una ejecución detenida sin perder documentos, repetir decisiones obsoletas ni publicar registros duplicados. Acotar recursos y aislar errores de archivo de fallos de infraestructura.

`mason/data/pipelines/checkpoints.py` guarda referencias de extracción por proyecto cuando `checkpoints` está activo. Incluye configuración, fuente, ruta y versiones de algunas dependencias. Omite reparaciones pendientes, extracciones parciales y configuraciones con motores alternativos PDF. Se releen los bytes y se repiten calidad, privacidad y selección. `run_pipeline` procesa entradas en serie, rechaza una carpeta existente, escribe un shard y limpia la carpeta al propagar excepciones. Un cierre abrupto puede dejar restos. `verify_run` vuelve a comprobar artefactos. El puerto `RunStore` de Constitución existe, pero su compatibilidad con curaduría requiere evaluación.

**Dependencias** · El control de ejecución puede empezar con el flujo actual. Alinear transacciones con 21, retención con 23 y el cierre global de grupos con 24. CORPUS-28 usará los límites y la publicación establecidos aquí.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Ampliar | `mason/data/pipelines/checkpoints.py`, `mason/data/pipelines/txt.py` | Separar extracción reutilizable de progreso transaccional y exponer reanudación explícita. |
| Crear | `mason/data/pipelines/execution.py`, `mason/data/pipelines/progress.py` | Coordinación acotada, estados persistentes, exclusión de escritores y cancelación. |
| Revisar | `mason/data/exporters/jsonl.py`, `mason/data/reports/io.py`, `mason/data/reports/manifests.py` | Preparación en el mismo sistema de archivos, cierre y publicación verificable. |
| Ampliar | `mason/data/config.py`, `mason/data/reports/run_report.py` | Límites, estados, métricas y consultas locales por etapa, ruta y motivo. |
| Evaluar | `mason/constitution/persistence/ports.py` | Comprobar qué metadatos admite `RunStore` mediante un adaptador opcional. |
| Añadir | `tests/data/test_resume.py`, `tests/data/test_execution_limits.py`, `docs/data/execution.md` | Pruebas en subprocesos y guía de recuperación. |

## Contrato propuesto

- Un coordinador por proyecto y ejecución confirma avances. Registrar versión de esquema, inventario congelado, configuración efectiva, políticas, motores, padre e identificadores de artefactos. Estados explícitos para preparación, procesamiento, selección, publicación, verificación y finalización, con interrupciones recuperables y fallos terminales.
- Mantener el rechazo de `run_id` existente en una llamada normal. La reanudación debe distinguir una ejecución propia incompleta de una entrega final o una carpeta ajena. Nunca borrar una entrega verificada para volver a ejecutarla.
- La caché evita extracción repetida. El registro de progreso determina qué falta publicar. Las decisiones dependen de permisos actuales, política de privacidad, catálogo de exclusión y conjunto completo de candidatos.
- El resultado lógico y el orden de salida son independientes del orden de finalización. Guardar datos variables como duración y consumo fuera de la identidad determinista de los registros.

## Pasos ordenados

1. Medir el coste de la ruta en serie. Identificar colecciones completas en memoria, en particular `_load_documents` durante la verificación. Introducir lectura por referencia o lotes acotados antes de aumentar concurrencia.
2. Persistir un diario versionado fuera del directorio final. Registrar por entrada el hash de insumos y el último artefacto verificado. Reutilizar la infraestructura local transaccional de 21 si es adecuada. Probar actualización y recuperación de escrituras incompletas.
3. Añadir cola acotada y procesos aislados para motores que lo requieran. Limitar tiempo, memoria, bytes y handles. Cerrar procesos hijos y limpiar temporales al cancelar. Reportar límites que la plataforma no pueda imponer.
4. Hacer explícita la invalidación por configuración, código, extractor, esquema y dependencias. Mantener la exclusión de rutas que no puedan identificarse de forma reproducible. Verificar identidad del snapshot y volver a aplicar las políticas posteriores.
5. Confirmar grupos y representantes antes de exportar. Escribir segmentos provisionales con conteos y hashes. Descartar el segmento incompleto, reconstruir desde el último límite válido y verificar el conjunto antes de hacerlo visible. Evitar anexar bytes a un gzip truncado.
6. Exponer resumen y consulta de fallos sin texto privado. Conectar con el puerto común si admite los estados y la identidad exigidos. Mantener una API Python utilizable sin tracker ni Task API general.

## Pruebas y aceptación

- [x] Interrumpir un subproceso después de un snapshot, entre dos registros, tras cerrar un shard y antes de publicar el informe. Reanudar converge a los mismos IDs, textos, referencias, particiones y hashes de contenido que una ejecución limpia.
- [x] Dos escritores simultáneos no publican el mismo run. Un directorio ajeno, un enlace simbólico, una referencia alterada o una configuración incompatible se rechazan sin destruir datos.
- [x] Un documento inválido no elimina los válidos. Un error de almacenamiento o una incoherencia global impiden declarar éxito. Comprobar cancelación, expiración de tiempos y ausencia de temporales huérfanos.
- [x] Medir memoria máxima, rendimiento y reutilización con uno y varios procesos. Ejecutar `.venv/bin/python -m unittest discover -s tests/data` y `git diff --check`.

## Riesgos y decisiones al implementar

Acordar alcance de reanudación entre versiones, retención de estados cancelados y límites por plataforma antes de activar paralelismo por defecto. Evaluar garantías de renombrado y sincronización en el almacenamiento real. No crear un segundo tracker ni cambiar el esquema constitucional para cubrir detalles internos de archivos.

## Resultado del incremento

La opción `execution` separa la caché de extracción del diario de progreso por entrada y segmento. Se reconstruyen las decisiones, se verifican referencias y líneas de segmentos confirmados y se publica el directorio verificado mediante renombrado sin reemplazo. La verificación del corpus lee los snapshots por referencia. El coordinador conserva en memoria el inventario, los informes y las decisiones globales. El puerto `RunStore` no proporciona transacciones de archivos. Se mantienen los contratos constitucionales sin cambios. Consultar [operación y recuperación](../docs/data/execution.md).

Medición local orientativa en Python 3.13.12 con cuatro TXT sintéticos, segmentos de dos registros y gzip. Se incluye la verificación. RSS en KiB. El máximo por hijo no es una medición agregada de todos los procesos.

| Ejecución | Pasada | Documentos/s | RSS coordinador | RSS hijo máx. | Aciertos |
|---|---|---:|---:|---:|---:|
| Serie | Fría | 1,021 | 33512 | 0 | 0/4 |
| Serie | Repetida | 1,116 | 33640 | 0 | 4/4 |
| Dos procesos | Fría | 1,039 | 34332 | 33712 | 0/4 |
| Dos procesos | Repetida | 1,276 | 34588 | 34460 | 4/4 |

Reproducir con `.venv/bin/python -m tests.data.execution_benchmark 0` y `.venv/bin/python -m tests.data.execution_benchmark 2`. Muestra insuficiente para recomendar un tamaño de pool o garantías de rendimiento. No se ha probado almacenamiento distribuido ni pérdida de alimentación. La retención de diarios y temporales externos sigue bajo control del proyecto.

### Verificación local

Se forzó la salida del subproceso tras el snapshot, entre registros, al confirmar un segmento y antes de escribir el informe. Los cuatro reintentos reprodujeron los hashes de los shards y las decisiones de una ejecución limpia. En los dos últimos cortes se reutilizaron uno y dos segmentos respectivamente. Se comprobó la exclusión mutua y el rechazo de permisos, inventario, configuración, snapshot y shard alterados. Se probaron cancelación, vencimiento de plazo con reloj controlado, fallo de escritura y limpieza de temporales de publicación.

Python 3.13.12. Pasaron 257 pruebas distintas. La suite de datos ejecutó 227 casos y después se añadieron y ejecutaron dos más de forma dirigida. También pasaron 16 pruebas de contratos, 5 de fuentes constitucionales y 7 de particiones de evaluación. Pasaron `uv lock --check --offline` y `git diff --check`.
