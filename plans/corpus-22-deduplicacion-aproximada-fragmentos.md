# CORPUS-22 — Deduplicación aproximada y fragmentos repetidos

**Estado** · Implementación local opt-in. Umbrales provisionales y evaluación exclusivamente sintética.

**Base revisada** · `feat/corpus-pipeline` en `9e79d18`. `CORPUS_PIPELINE_SPEC.md` §§10.1, 10.4, 14–16 y §18, lote 22.

**Planes relacionados** · [CORPUS-21](corpus-21-deduplicacion-exacta-persistente.md) · [CORPUS-24](corpus-24-descontaminacion-particiones-grupos.md) · [CORPUS-27](corpus-27-evaluacion-regresiones-robustez.md)

## Objetivo y contratos existentes

Encontrar ediciones cercanas y pasajes compartidos entre documentos con un coste medible. Conservar diferencias materiales y ofrecer candidatos auditables para revisión y separación de conjuntos. Hoy `mason/data/selection.py` solo identifica igualdad determinista. `mason/data/normalization/pdf_structure.py` suprime capas locales superpuestas, sin comparar obras.

**Dependencias** · Usar las identidades de CORPUS-21. Se pueden preparar pares etiquetados con 27 desde ahora. Entregar coincidencias verificadas a 24 mediante un contrato independiente del motor. La separación exacta de 24 no debe esperar a este lote.

## Impacto arquitectónico y operaciones previstas

| Operación | Ruta | Responsabilidad |
|---|---|---|
| Crear | `mason/data/similarity.py` | Segmentación para comparación, firmas, recuperación de candidatos y verificación de pares. |
| Crear | `mason/data/fragments.py` | Huellas por bloque o intervalo y clasificación de repeticiones protegidas. |
| Ampliar | `mason/data/selection.py`, `mason/data/config.py`, índice de 21 | Configuración explícita, persistencia segregada y decisiones reproducibles. |
| Integrar | `mason/data/pipelines/txt.py`, `mason/data/reports/` | Resumen, vínculos entre revisiones, motivos, límites y abstenciones. |
| Añadir | `tests/data/test_similarity.py`, `tests/data/test_fragments.py`, `docs/data/similarity.md` | Conjunto etiquetado, métricas y ejemplos de revisión. |

## Contrato propuesto

El modo inicial queda desactivado. El primer modo activo informa candidatos sin suprimir texto. Cada par ordenado por IDs conserva revisiones, política, unidad, parámetros, semilla, medida exacta, denominadores, cobertura y motivo. Distinguir candidato, coincidencia verificada, relación para evitar fuga y decisión editorial. Solo una decisión explícita y trazable puede excluir una variante de la vista.

## Pasos ordenados

1. Preparar pares positivos, negativos y ambiguos con etiquetas separadas para duplicación, contaminación y preservación editorial. Reservar una partición de evaluación separada del ajuste de umbrales.
2. Producir secuencias de palabras o caracteres según perfil y escritura. Mantener localizadores originales. Los textos cortos, vacíos o sin señal suficiente deben abstenerse con motivo.
3. Comparar una referencia exhaustiva sobre una muestra pequeña con MinHash y LSH sobre el índice. Fijar tamaño de secuencia, número de permutaciones, bandas, semilla y versión. Acotar memoria, cubetas y pares por documento. Reportar truncamiento en vez de contar lo omitido como negativo.
4. Verificar candidatos con Jaccard calculado sobre las secuencias reales y cobertura direccional para fragmentos contenidos. Registrar diferencias en cifras, negaciones y cláusulas. La proximidad de A con B y B con C no justifica eliminar C por semejanza con A.
5. Detectar repeticiones por párrafo o región. Proteger citas, versos, fórmulas, código, estribillos y cláusulas legales. Si se autoriza excluir fragmentos, crear una vista derivada con mapa de intervalos y motivo por cambio. Conservar el original y sus anclajes.
6. Integrar el resultado antes de asignar particiones. Recalcular elegibilidad por finalidad y conservar un orden estable para pares y representantes. Invalidar la caché al cambiar política, motor o revisión.

## Pruebas y aceptación

- [x] Probar una edición con cabecera distinta, una traducción, una cita común, texto CJK, una negación añadida y un importe modificado. Conservar diferencias materiales y diagnosticar casos ambiguos.
- [x] Medir recuperación de candidatos, precisión y exhaustividad final por perfil, falsos positivos, pares examinados frente al total, tiempo y memoria. Reportar denominadores y abstenciones.
- [x] Reordenar entradas y variar el número de trabajadores conserva pares y decisiones con la misma semilla. Forzar una cubeta saturada produce un informe de cobertura incompleta.
- [x] Desactivar el módulo conserva las salidas exactas de 21. Activar solo informe no cambia texto ni concede permisos. Ejecutar `.venv/bin/python -m unittest discover -s tests/data` y `git diff --check`.

## Riesgos y decisiones al implementar

Decidir umbrales por perfil tras medir la muestra de 27. Evaluar una implementación local frente a dependencias opcionales como `datasketch` solo si compensa en precisión, recursos y mantenimiento. Revisar licencia, compatibilidad con Python 3.13 e importación sin extras antes de tocar `pyproject.toml` o `uv.lock`. Las firmas y las secuencias de evaluación requieren la misma protección que sus fuentes.

## Resultado del incremento

El motor `minhash-lines-1` usa la biblioteca estándar y un índice temporal de bandas y regiones con límites explícitos. Las firmas persistentes usan una tabla independiente de SQLite por proyecto cuando se habilita el índice de CORPUS-21. El informe 1.4 enlaza el análisis verificable con pares, revisiones, medidas, señales de cambio y cobertura. No se añadieron dependencias. La selección exacta funciona sin activar la similitud.

El modo inicial `report` no modifica el reparto. En `group`, CORPUS-24 utiliza los pares verificados para separar componentes y puede consultar un catálogo protegido con secuencias autorizadas. Los conflictos explícitos detienen la publicación. Los documentos cercanos conservan sus revisiones y sus permisos. No se autorizó suprimir pasajes o variantes. La detección de fragmentos se limita a regiones exactas de una línea por hoja, con anclajes Unicode, sin generalizar a equivalencia semántica. Ver [API, límites y configuración](../docs/data/similarity.md).

### Medición de referencia

La muestra sintética separa dos pares de desarrollo y ocho de prueba. Etiqueta por separado duplicación, riesgo de fuga y preservación. La métrica de riesgo considera positivas las relaciones verificadas de proximidad y contención. Las dos variantes materiales son ambiguas para duplicación y positivas para fuga. La cita compartida y la traducción son controles negativos léxicos.

| Perfil de prueba | Pares etiquetados | Positivos recuperados | Precisión | Exhaustividad | Falsos positivos | Abstenciones por par |
|---|---:|---:|---:|---:|---:|---:|
| Palabras | 7 | 4/4 | 4/4 | 4/4 | 0 | 1 |
| Caracteres | 1 | 1/1 | 1/1 | 1/1 | 0 | 0 |

Sobre las 16 entradas de prueba, la búsqueda examinó 38 de 120 pares y recuperó 37 de 37 coincidencias del criterio exhaustivo. Hubo 29 pares cercanos, 8 de contención y uno de fragmento. Dos documentos cortos quedaron sin señal suficiente. Varias entradas repiten el mismo original, por lo que estos 37 pares no son 37 etiquetas independientes. Una ejecución local del motor sobre la muestra reservada tardó 0,2916 s y registró 257 071 bytes de pico con `tracemalloc`, excluyendo extracción y referencia exhaustiva. Reproducir con `.venv/bin/python -m tests.data.similarity_benchmark`. La muestra no permite establecer umbrales de producción. CORPUS-27 necesita casos reales autorizados.

### Verificación local

Python 3.13.12. Pasaron 271 pruebas en tres suites separadas, con 249 de curaduría, 16 de contratos y 6 de fuentes constitucionales. También pasaron `git diff --check` y `uv lock --check --offline`.

El modo de informe conservó los hashes de los shards de entrenamiento de la ruta exacta. Se reprodujeron los pares y decisiones al invertir el orden de entrada y al comparar ejecución en serie con dos procesos. La saturación de cubetas marcó cobertura incompleta. Se comprobó la invalidación de firmas por semilla, el rechazo de puntuaciones alteradas y la preservación de permisos y cuarentenas. El catálogo aproximado excluyó dos variantes que habían superado la comprobación exacta y conservó el control negativo.
