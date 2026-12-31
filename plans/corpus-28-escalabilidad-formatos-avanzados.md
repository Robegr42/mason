# CORPUS-28 — Escalabilidad y formatos avanzados

**Estado** · Piloto JSONL implementado y verificado. Extras y formatos adicionales aplazados según demanda.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§7, 12, 14, 16–17 y §18, lote 28.

**Planes relacionados** · [CORPUS-25](corpus-25-ejecucion-reanudacion-reportes.md) · [CORPUS-26](corpus-26-vistas-finalidad-interoperabilidad.md) · [CORPUS-27](corpus-27-evaluacion-regresiones-robustez.md)

## Objetivo y contratos existentes

Aumentar capacidad de proceso o interoperabilidad cuando el volumen o un consumidor concreto lo justifique. Mantener JSONL como contrato canónico y preservar la importación ligera de `mason.data`.

`JsonlExporter` escribe registros incrementales con límites por registro y gzip reproducible. `TrainingCorpusManifest` ya admite varios `ShardArtifact` y comprueba rutas, hashes y conteos. CORPUS-25 ya incorporó rotación por registros y lectura de snapshots individuales. CORPUS-28 añade rotación opcional por bytes y evita comprobaciones repetidas. No hay exportador Parquet ni integración de DataTrove en esta rama.

**Dependencias** · Medir primero con 27. Reutilizar selección y grupos de 21–24, publicación y recuperación de 25 y los contratos por finalidad de 26 cuando correspondan. Los formatos de entrada no requieren adoptar un nuevo backend de ejecución.

## Impacto arquitectónico y operaciones previstas

| Operación condicionada | Ruta | Responsabilidad |
|---|---|---|
| Ampliar | `mason/data/exporters/jsonl.py`, `mason/data/pipelines/txt.py` | Rotación determinista por registros o bytes y cierre recuperable. |
| Ajustar | `mason/data/reports/manifests.py`, `mason/data/reports/run_report.py` | Verificación incremental, orden, identidad y consistencia entre shards. |
| Crear si se aprueba | `mason/data/exporters/parquet.py` | Adaptador opcional con schema explícito, validación y equivalencia lógica. |
| Evaluar por separado | `mason/data/registry.py`, `mason/data/extractors/`, `mason/data/ingestion/scanner.py` | Registro, detección, cuotas y pruebas de cada formato solicitado. |
| Revisar solo al adoptar extras | `pyproject.toml`, `uv.lock` | Compatibilidad, licencias, coste de instalación e importación diferida. |
| Añadir | `tests/data/test_sharding.py`, `tests/data/test_export_equivalence.py`, `docs/data/scale.md` | Pruebas de volumen y registro de decisiones por alternativa. |

## Contrato propuesto

Cada opción debe demostrar un beneficio frente a la base de 27 para una carga definida. Registrar antes del piloto el consumidor, cuello de botella, volumen, recursos disponibles y criterio de éxito. Si no existe demanda demostrada, documentar la decisión de aplazar sin incorporar módulos vacíos ni dependencias.

## Pasos ordenados

1. Perfilar lectura, extracción, índice, verificación y escritura en distintas escalas. Separar tiempo de CPU, memoria, E/S y tamaño en disco. Corregir primero cargas completas innecesarias y comparar de nuevo.
2. Si se necesita particionar archivos, definir topes por registros y bytes sin comprimir, orden estable, nombres y tratamiento de registros demasiado grandes. Rotar solo entre registros. Conservar el modo de un archivo, evitar shards vacíos y no confundir límites físicos con particiones lógicas.
3. Verificar todos los shards de forma incremental. Mantener un índice acotado o en disco para detectar IDs, revisiones y grupos incompatibles entre archivos. Publicar el manifiesto solo al verificar el último segmento. Reanudar una interrupción con el protocolo de 25.
4. Si un consumidor requiere Parquet, proyectar los registros canónicos con tipos, nulos, referencias y orden explícitos. Comparar tras lectura independiente y verificar metadatos, grupos y conteos. Identificar formato y versión en el manifiesto. Mantener disponible JSONL sin extras.
5. Evaluar DataTrove frente al recorrido local con las mismas entradas, versiones, límites y decisiones. Adoptarlo únicamente mediante un adaptador opcional si mejora el coste medido y conserva control local, permisos, trazabilidad y reanudación.
6. Abrir un piloto independiente por formato demandado entre DOC legado, LaTeX, PPTX, MOBI/AZW sin DRM u otros motores. Registrar soporte de estructura, licencias, cuotas y pérdidas. No ejecutar macros, compilar documentos, descargar recursos, eludir DRM ni reconstruir texto mediante OCR. Abstenerse cuando no haya texto verificable.

## Pruebas y aceptación

- [x] La ruta sin extras conserva importación ligera y el recorrido JSONL anterior. No se añadieron extras. Para futuras incorporaciones exigir diagnóstico explícito si falta el extra solicitado. Ejecutar `.venv/bin/python -m unittest discover -s tests/data` y `git diff --check`.
- [x] Forzar cero registros, límite exacto, cambio de shard, registro sobredimensionado y fallo a mitad de publicación. Comprobar detección de archivo perdido, desordenado, duplicado o alterado y ausencia de duplicación al reanudar.
- [x] Comparar una salida de un shard, otra de varios y, si se adopta, Parquet. Deben coincidir texto, IDs, referencias, permisos de selección, nulos, grupos y orden lógico. Las diferencias de bytes entre formatos se registran por separado.
- [x] Para cada opción adoptada, adjuntar resultados reproducibles de rendimiento, memoria, licencia y fidelidad. Si cambian dependencias, comprobar `uv lock --check --offline` y probar con el extra presente y ausente.

## Riesgos y decisiones al implementar

Un cambio de backend puede introducir costes de instalación, orden no determinista o pérdida de tipos. El criterio de salida admite descartar una alternativa con evidencia. Acordar límites de hardware y demanda antes de activar cada piloto. La finalización del núcleo 21–27 es independiente de este lote opcional.

## Piloto local de JSONL

Consumidores de prueba, el lector JSONL y la verificación de entrega de CORPUS-25. El checkout ya rota por número de registros y verifica snapshots individualmente. El posible cuello de botella es la repetición de lecturas de snapshots y decodificación de shards en `verify_run`. Otro riesgo es que tamaños de texto dispares generen archivos lógicos muy desiguales.

Comparar 4 y 12 TXT sintéticos alternando cuerpos de 128 y 8192 bytes, en serie sobre Linux local, sin procesos de extracción, con gzip, índice de identidad y segmentos de hasta cuatro registros. Medir CPU, reloj de pared, RSS máximo del proceso, lecturas de snapshots, validaciones de registros, volumen lógico y físico. Criterios antes del cambio, eliminar una pasada completa por snapshots y otra por JSONL sin omitir comprobaciones, reproducir los registros lógicos y acotar cada segmento a 12 KiB sin comprimir cuando se solicite. Es un presupuesto de prueba, no un límite predeterminado ni una estimación de la demanda real.

## Resultado del piloto

Ver [mediciones de escala](../docs/data/scale.md) y `tests/data/scale_benchmark.py`. Sobre 12 entradas, las lecturas de snapshots bajaron de 60 a 24 y las validaciones JSONL de 48 a 12. Se conservaron los hashes lógicos para ambos tamaños. El límite de 12 KiB redujo el máximo por archivo de 18984 a 10206 bytes sin comprimir y elevó el total gzip de 2924 a 3586 bytes. Queda desactivado por defecto.

La verificación conserva en memoria claves y referencias proporcionales al manifiesto. No se acreditó necesidad de un índice temporal en disco, un ejecutor adicional ni otro formato. No se adoptaron dependencias ni se cambiaron los contratos de los registros.

### Verificación final

Python 3.13.12 en Linux. Pasaron 291 pruebas en tres suites separadas, 269 de curaduría, 16 de contratos y 6 de fuentes constitucionales. La primera ejecución detectó una incompatibilidad de firma en la verificación independiente de selección. Se restauró la llamada anterior y se repitieron las suites sin modificar la prueba del recibo manipulado.

El benchmark predeterminado de CORPUS-27 verificó 24 de 24 casos sin regresiones. El piloto de 12 TXT con límite de 12288 bytes reprodujo el hash lógico de la base, 24 lecturas, 12 validaciones y 6 segmentos. Pasaron `git diff --check` y `uv lock --check --offline`. Las conclusiones de rendimiento se limitan a esta muestra.
