# Evaluación local de curaduría · CORPUS-27

La suite ordinaria trabaja con entradas sintéticas. No busca documentos del proyecto.
Los resultados miden regresiones de estas entradas. No permiten estimar precisión
en otros documentos, elegir un motor predeterminado ni calibrar `overall_quality`.

## Ejecución con Python 3.13 en Linux

```bash
# Comprobar la referencia histórica y generar los informes en un directorio privado nuevo
umask 077
out=$(mktemp -d)
.venv/bin/python -m tests.data.curation_benchmark
.venv/bin/python -m tests.data.benchmarks > "$out/local.json"
.venv/bin/python -m tests.data.benchmarks --shared > "$out/summary.json"
.venv/bin/python -m tests.data.benchmarks --backends > "$out/engines.json"
wc -c "$out"/*.json
```

La referencia histórica `synthetic-1` conserva sus cinco casos PDF y su salida.
`synthetic-2` incluye esas cinco entradas y amplía la comparación a 24 casos en
13 formatos. Hay 22 positivos y dos rechazos esperados. Se anotaron los ejemplos
a partir de los originales sintéticos y se cotejaron con los localizadores y la
representación TXT del checkout. Son pruebas de regresión, sin anotación ciega.
Los ZIP usan fechas constantes. Los hashes fijan las entradas, anotaciones y
resultados por caso de las dos políticas en `tests/data/benchmarks/__main__.py`.

En los PDF, `layout` usa orden geométrico. `structure` añade párrafos, elementos,
diagnóstico y recuperación de caracteres. Esta combinación difiere de la prueba
histórica, que solo añade estructura. Los demás formatos usan el mismo extractor
en ambas pasadas como control. Las pruebas XML y de registros leen únicamente el
campo declarado. Las referencias corresponden a la vista TXT antes de la
normalización del pipeline. Los perfiles son estratos de anotación, independientes
de la configuración de calidad.

`--backends` usa solo los adaptadores opcionales instalados, de uno en uno, en
subprocesos locales con `compare_pages=True`. Cada uno se compara con `structure`
en los mismos PDF. Se evalúa la decisión del selector con ese motor adicional.
El entorno identifica dependencias ausentes con versión nula. La comparación
forzada no mide la frecuencia natural de fallback. La reparación usa el doble
local de qpdf de CORPUS-16 y vuelve a verificar la entrega. No mide qpdf real.

## Lectura y revisión

El informe local separa casos, formato, perfil, idioma, configuración, digest,
commit, hashes del código y pruebas, versiones y entorno. `--shared` omite
identificadores y diagnósticos individuales. Se genera en otra ejecución y sus
tiempos pueden variar. El comando sintético devuelve 1 después de escribir el
JSON si `review` contiene motivos. Revisar el caso y la política indicados,
también si hay mejoras de velocidad. Un cambio de hash exige comparar las filas
con la ejecución anterior y justificar una nueva versión antes de actualizar la
base. La aprobación de un cambio de valores predeterminados es otra decisión.

Los pares de enteros representan numerador y denominador. Un denominador cero
significa que la medida no aplica. Las sumas son microagregadas.

- `evaluated` compara referencias disponibles y autorizadas con las solicitadas.
  Una exclusión queda fuera de las puntuaciones y dentro de ese denominador.
- CER y WER son distancias de edición sobre caracteres Unicode y palabras
  divididas por espacios en blanco, respectivamente, por unidades esperadas.
  La vista literal incluye el LF final. La normalizada colapsa el espacio en
  blanco. Dividir en palabras ya descarta diferencias de espaciado.
- Una salida ausente cuenta como borrado completo en un positivo. Una parcial
  conserva su texto medible y pierde cobertura. `coverage` requiere extracción
  completa dentro del límite. Se admiten regiones de hasta 2048 caracteres,
  128 hojas y 16 MiB de entrada. Una anotación excesiva impide ejecutar.
  Una salida excesiva se puntúa como vacía y se registra en `over_limit`.
- Las hojas se emparejan por texto literal y orden de aparición para repetidos.
  Precisión usa hojas emitidas y exhaustividad usa hojas anotadas. El tipo
  se comprueba aparte. El orden cuenta pares concordantes sobre todos los
  pares esperados, incluidas omisiones. Los anclajes requieren página y
  localizador anotados y resolución de la hoja completa mediante `resolve_span`
  para evaluación. `cid_exact` exige recibo de recuperación y texto exacto.
- La aceptación requiere estado completo. Los falsos rechazos cuentan fallos en
  positivos y las falsas aceptaciones cuentan completos en negativos. Un negativo
  solo acierta con el primer código de rechazo anotado. Las abstenciones por
  parcialidad o exceso de tamaño se separan de las de layout por página.
  Los intentos adicionales y fallos de motor se cuentan según `PDF_COVERAGE`
  o el recibo de cobertura del rechazo. `selector_abstentions` cuenta páginas
  sin candidato elegido sobre intentadas. La recuperación posterior puede
  producir texto. `selector_reasons` y `backend_errors` separan los motivos
  de la decisión y los errores del motor en el informe local. Consultar los
  [resultados de comparación](../../plans/corpus-27-evaluacion-regresiones-robustez.md).
- El ensayo TXT con seis archivos mide catálogo exacto, falsos positivos de
  correo, herencia de partición y caché. La cancelación forzada se reintenta
  una vez y se comparan shards y particiones. El reloj de pared y CPU del padre
  cubren la llamada al pipeline. El pico RSS es acumulado del proceso en KiB,
  y el almacenamiento son bytes lógicos acumulados. La tasa usa MB decimales.
  Frío y caliente se refieren a la caché de Mason, sin vaciar la del sistema.
- Se reutilizan los pares reservados de [similitud](similarity.md). `near` se
  compara con cinco etiquetas de duplicación conocidas. Precisión es
  `tp / predicted` y exhaustividad es `tp / positives`. Para riesgo de fuga se
  incluye también contención. La comparación exhaustiva usa el mismo criterio
  léxico y varios pares comparten original. No son observaciones independientes.

## Protocolo para material real pendiente

Una persona responsable debe aprobar por proyecto uso local, licencia, finalidad
de evaluación, custodia y retención de originales y transcripciones. Conservar
fuera del checkout un inventario versionado con IDs opacos, procedencia y
revisiones exactas, hashes, formato, idioma, perfil, grupo de obra y partición.
Asignar obras y variantes juntas antes de ajustar. Reservar prueba y registrar
el catálogo autorizado de [exclusión](splits.md) antes de preparar entrenamiento.
Una partición nula de producción no concede acceso.

Dos anotadores deben transcribir independientemente regiones pequeñas con
límites fijos, orden, espacios, saltos, guiones, cifras, negaciones, tablas,
notas, fórmulas literales, bloques, páginas y localizadores. Documentar cada
desacuerdo y su resolución, revisores y versión anterior. Si falta evidencia,
dejar pendiente y declarar la ausencia. No reconstruir texto ilegible ni usar OCR.
Congelar referencias y criterios por categoría antes de abrir prueba.

La interfaz Python de pruebas `tests.data.benchmarks.report.evaluate` recibe
`version, refs, resolve, read, split="test"`. El proyecto prepara en memoria
las anotaciones autorizadas `Reference` y `Leaf` de `references.py` y entrega
el inventario completo para verificar separación entre `tune`, `dev` y `test`.
El adaptador local `resolve(key)` devuelve el SourceRecord vigente. Debe coincidir
con el congelado, tener licencia, estado aceptado, documento y permiso explícito
de evaluación sin restricciones de ámbito. Solo entonces se llama a `read(key)`
para obtener bytes originales con hash coincidente. El adaptador debe limitar
la lectura, validar rutas y aplicar privacidad, revocaciones y demás restricciones.
No usar permisos sintéticos para proyectos reales.

Los fallos de resolución se resumen sin mensajes privados. El informe local y
los originales son restringidos. `shared(report)` filtra los resultados por
lista permitida. Revisar riesgo de identificación en muestras pequeñas antes
de compartir incluso agregados. La evaluación real sigue abierta, sin muestra
autorizada, márgenes aprobados ni estimación de precisión poblacional.
