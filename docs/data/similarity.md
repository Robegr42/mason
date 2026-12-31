# CORPUS-22 · Comparación local de ediciones y fragmentos

La opción `data_curation.similarity` está desactivada por defecto. El análisis usa la biblioteca estándar, sin modelos ni servicios externos. Los umbrales son provisionales. Empezar por el informe y revisar los ejemplos del proyecto antes de adoptar una política de separación.

## Activar el informe

Integrar estas opciones en la configuración del pipeline.

```yaml
data_curation:
  similarity:
    mode: report
    profile: auto
    seed: 22
    width: 3
    permutations: 48
    bands: 16
    jaccard_permille: 800
    containment_permille: 900
    max_bucket: 64
    max_pairs_per_document: 64
    max_shingles: 10000
```

Un mapa vacío activa estos valores. Omitir la sección conserva el contrato anterior. `report` propone pares sobre los snapshots disponibles. Mantiene la selección exacta y las asignaciones originales. No reactiva entradas rechazadas ni concede permisos. Como cualquier cambio de configuración, puede invalidar checkpoints y aprobaciones de privacidad ligadas al digest de configuración. Las copias que son alias binarios sin snapshot no se analizan por separado. Activar `identity_index` si se necesita evaluar cada origen. Se excluyen los snapshots parciales del cálculo.

Para unir componentes antes de repartir particiones, elegir explícitamente `mode: group`. Se requiere el corpus o una de las [vistas documentales](views.md). Solo se enlazan pares verificados como `near` o `containment`. Una cadena de enlaces comparte componente por precaución, aunque sus extremos no tengan una coincidencia verificada entre sí. Dos asignaciones explícitas incompatibles detienen la publicación con `SPLIT_CONFLICT`. Para asignaciones automáticas siguen siendo necesarias las opciones de [particiones](splits.md). Un nulo no habilita entrenamiento.

En ambos modos las revisiones y los originales permanecen intactos. El único mecanismo que elige un representante de contenido idéntico es la [selección exacta](selection.md). CORPUS-22 no autoriza eliminar variantes, fusionar fuentes, suprimir pasajes o reemplazar citas. La exclusión por evaluación se activa de forma independiente.

## Qué compara Mason

1. Se parte de la vista TXT canónica `plain-nfc-1`. Para comparar se aplica NFC y `casefold`. El perfil `word` usa palabras Unicode y `character` usa caracteres alfanuméricos. `auto` cambia a caracteres al identificar kana, ideogramas CJK básicos o sílabas hangul en el texto. Es una heurística de escritura, sin detección de idioma ni traducción. Cada unidad de comparación es una secuencia de `width` tokens consecutivos. Se comparan conjuntos de secuencias distintas.
2. MinHash usa una familia de permutaciones afines deterministas y LSH divide la firma en bandas de igual tamaño. Una banda idéntica genera un candidato. También se proponen pares al coincidir la huella de una línea completa. La comprobación compara las secuencias y los textos reales en memoria. Una colisión de firma por sí sola no enlaza documentos.
3. El informe conserva intersección, unión y tamaños de ambos conjuntos. `jaccard`, `coverage_left` y `coverage_right` son pares de enteros con numerador y denominador, o nulos si este es cero. El umbral de Jaccard por defecto es 800 por mil. Si no se alcanza, se comprueba si al menos el 900 por mil del conjunto menor está contenido en el mayor. Ambos criterios necesitan ocho unidades compartidas como mínimo. Un perfil distinto o señal insuficiente impiden afirmar similitud.
4. Se señalan cambios en listas de cifras y en un repertorio acotado de negaciones y expresiones de obligación o excepción. Sus etiquetas son motivos para revisión editorial. No constituyen interpretación jurídica, equivalencia semántica ni garantía de detectar toda diferencia material.
5. Las regiones se anclan a la hoja original con ID, offsets Unicode de inicio y fin exclusivo y hash del extracto exacto. Se registran líneas no vacías de al menos ocho caracteres tras quitar espacios en los extremos para medir longitud. La igualdad conserva espacios originales. Los tipos de bloque y marcadores literales ayudan a señalar citas, versos, fórmulas, código, estribillos y cláusulas legales. Ante duda se conserva el texto. Un fragmento común aislado no basta para enlazar las obras.

## Lectura y auditoría

```python
from mason.data import verify_run
from mason.data.reports.io import read_json_object

report = verify_run(result.run_dir, config.project.storage_root)
if report.similarity:
    evidence = read_json_object(result.run_dir / report.similarity["path"])
    summary = evidence["summary"]
    candidates = evidence["pairs"]
```

El informe de ejecución 1.4 enlaza `reports/similarity.json` por hash y mantiene la versión base de las vistas. El archivo de análisis 1.0 identifica el motor `minhash-lines-1`, la política, límites, revisiones, snapshots, firmas por digest y evidencia de cada par ordenado. `via` distingue recuperación por bandas y por líneas. `relation` indica proximidad, contención, fragmento común, puntuación inferior al umbral o abstención. `same_identity` distingue la identidad canónica exacta. `link` indica si ese par participa en el cierre de componentes. Los motivos de revisión y los intervalos no contienen el pasaje.

En modo de agrupamiento la evidencia de partición `groups-2` incluye la política y el digest de análisis. El verificador del corpus reconstruye primero los pares y después los componentes. Las ejecuciones anteriores conservan `groups-1`. La verificación del informe en ambos modos recalcula la selección de candidatos y sus medidas desde snapshots sin utilizar firmas en caché. La publicación por segmentos de [CORPUS-25](execution.md) incluye el informe en el conjunto verificado.

Con `identity_index: true` la tabla SQLite separada `similarity_v1` guarda firmas por proyecto, digest de política y snapshot. Las firmas se confirman tras verificar la ejecución. `result.similarity_hits` cuenta reutilizaciones durante el análisis inicial. La verificación sigue recalculándolas. Reconstruir el índice de identidades exactas no repuebla la caché de firmas. Una ejecución posterior la regenera. Restringir el acceso a informes, SQLite y catálogos. Las huellas y relaciones permiten inferencias sobre material conocido y no son datos anónimos.

## Descontaminación aproximada optativa

Registrar el conjunto en el entorno de evaluación autorizado. El ejemplo solo usa una frase sintética.

```python
from mason.data.decontamination import register_catalog
from mason.data.similarity import SimilarityPolicy

policy = SimilarityPolicy(mode="group", compare_catalog=True)
digest = register_catalog(
    config.project.storage_root, config.project.id, "evaluacion-v1",
    ["El banco de pruebas reserva este pasaje sintético para comparar ediciones de texto locales."],
    authorized=True, similarity=policy,
)
```

Añadir al YAML el digest devuelto y la misma política usada al registrar.

```yaml
data_curation:
  split_policy:
    catalog_sha256: "<digest del catálogo autorizado>"
  similarity:
    mode: group
    compare_catalog: true
```

La consulta exacta sigue activa. La ruta aproximada añade huellas de secuencias por documento y línea con señal suficiente, ligadas a proyecto y perfil. Un índice invertido restringido cuenta las intersecciones entre huellas sin copiar texto de evaluación. No se publican identificadores de casos. El conjunto admite hasta 100 000 huellas adicionales sumadas entre sus regiones distintas. Rechaza documentos protegidos sin señal suficiente. Un catálogo solo exacto, ausente, alterado o de otra política no satisface la opción. Para usar otra política se requiere registrar una versión compatible a partir del material autorizado.

Una coincidencia protegida excluye el componente de entrenamiento y conocimiento. Si el contraste protegido se queda sin señal o excede el presupuesto se marca cobertura incompleta y se retiene el componente. La revisión constitucional conserva sus controles independientes. Ningún resultado certifica ausencia de contaminación.

## Límites y evaluación

| Parámetro | Valores permitidos |
|---|---|
| `width` | 2 a 8 |
| `seed` | 0 a 2³¹ − 1 |
| `permutations` | 4 a 128, divisible por el número de bandas |
| `bands` | 1 a 64 |
| Umbrales por mil | 1 a 1000 |
| `max_bucket`, `max_pairs_per_document` | 1 a 256 |
| `max_shingles` | 8 a 20 000 |

El motor limita el índice a 5000 documentos, 100 000 caracteres por documento y dos millones acumulados, 100 000 visitas a pares en cubetas y 10 000 pares verificados. Se consideran hasta 128 regiones por documento y se muestran hasta ocho regiones comunes por par. Para repeticiones internas se muestran hasta ocho líneas con sus dos primeros anclajes. El inventario, las referencias y los recibos siguen dependiendo del tamaño de la ejecución.

Una cubeta saturada se omite y marca a sus miembros. Los pares descartados por presupuesto no cuentan como negativos. `coverage: incomplete` señala límites o abstenciones y `indexed` significa que se completó el recorrido del índice. LSH puede no recuperar pares reales incluso sin saturación, en especial pasajes breves dentro de obras largas. El reparto interno solo usa aristas verificadas. Para una política que exija cobertura completa revisar el informe antes de consumir el resultado.

Ejecutar `.venv/bin/python -m tests.data.similarity_benchmark`. La referencia exhaustiva recorre todos los pares de una muestra sintética pequeña y mide recuperación frente al mismo criterio léxico. Por separado se evalúan los pares etiquetados por riesgo de fuga. La precisión y exhaustividad se calculan sobre esas etiquetas, no sobre decisiones de eliminación editorial. Ver los denominadores en el [plan 22](../../plans/corpus-22-deduplicacion-aproximada-fragmentos.md). La calibración con casos reales autorizados queda para CORPUS-27.
