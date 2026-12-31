# CORPUS-28 · Escala del recorrido JSONL local

## Tamaño de los archivos

En Linux, añadir estos campos a la sección de [ejecución recuperable](execution.md)
si un consumidor necesita acotar el tamaño lógico de los archivos.

```yaml
data_curation:
  execution:
    segment_records: 128
    segment_bytes: 8388608
```

El ejemplo fija 8 MiB. `segment_bytes` admite enteros de 1 a 2⁶³ − 1. Omitirlo
o usar nulo conserva el límite solo por registros y el digest de configuración
anterior. Sin `execution` se conserva la salida histórica en un solo archivo
cuando hay registros. El código de la implementación forma parte de la identidad
del diario y de los checkpoints. Iniciar un run nuevo después de actualizarlo.

El contador suma cada línea JSONL canónica en UTF-8 antes de comprimir, incluidos
referencias, metadatos, escapes y LF final. Es distinto de `text_bytes`, que
solo mide texto, y de `size_bytes`, que mide el archivo físico. Un gzip puede
incluso superar el tamaño lógico. Elegir el presupuesto según la restricción del
consumidor. El manifiesto no declara ese presupuesto por separado. Para auditar
un tope externo, sumar los bytes de las líneas descomprimidas por archivo.

Se cierra el archivo al alcanzar cualquiera de los topes o antes de añadir una
línea que excedería el límite. Un registro individual que no cabe en un segmento
vacío o supera `max_record_bytes` recibe `RECORD_TOO_LARGE`. Se mantiene la
selección habitual de otras copias elegibles. No se parte el registro ni se
publican segmentos vacíos. Una ejecución sin registros tiene una lista vacía.

Leer `training_corpus_manifest.shards` en el orden declarado. Los segmentos de
Mason se numeran desde `corpus-00000.jsonl` o `corpus-00000.jsonl.gz`, con
ancho mínimo de cinco cifras. Cuando un manifiesto múltiple usa exclusivamente
esos nombres, se rechazan huecos, inversiones y archivos sin registros.
Los nombres personalizados conservan el orden declarado. Los límites físicos
no intervienen en los grupos ni convierten una partición nula en entrenamiento.

Cada cierre guarda el digest de las líneas y el recibo del archivo. El diario
confirma segmentos y vuelve a comparar los registros al reanudar. Cambiar el
tope invalida la reanudación. La entrega provisional completa se verifica antes
de la publicación por renombrado.

## Qué conserva el verificador

Dentro de una llamada a `verify_run`, la primera lectura de cada snapshot
valida DocumentIR y calcula la huella exacta cuando hay recibos que la necesitan.
Selección e índice comparten esa huella recalculada. Si coincide en dos fuentes,
el índice sigue comparando textos. La verificación de entrenamiento comprueba
ruta y hash del manifiesto documental enlazado y reutiliza el ya verificado.
Comprueba cada registro contra el snapshot, el informe y la política de grupos
en un único recorrido de decodificación de los shards. La lectura física para
validar el hash se conserva. `verify_training_corpus_manifest` por separado
sigue verificando su propio manifiesto documental completo.

No se guardan textos para reutilizarlos entre verificaciones. Las referencias,
los recibos, los identificadores vistos y las relaciones de grupo siguen en
memoria y crecen con el inventario. El lector procesa un registro cada vez.
La memoria puede crecer con la línea más larga y el límite de escritura no
limita la descompresión de archivos ajenos. Los perfiles técnicos, las vistas,
la similitud y la reproducción de particiones pueden requerir lecturas extra.

## Piloto reproducible

```bash
# Ejecutar cada tamaño y política en un proceso nuevo
.venv/bin/python -m tests.data.scale_benchmark 4
.venv/bin/python -m tests.data.scale_benchmark 4 --segment-bytes 12288
.venv/bin/python -m tests.data.scale_benchmark 12
.venv/bin/python -m tests.data.scale_benchmark 12 --segment-bytes 12288
```

Cada ejecución usa un directorio temporal, un índice SQLite nuevo, TXT sintéticos
de dos tamaños, gzip y cuatro registros por segmento como máximo. El piloto
comprueba el SHA-256 de las líneas concatenadas contra la base anterior al cambio,
el número de validaciones y las lecturas de snapshots. Usar un tope que permita
exportar todos los registros para que se cumpla la comparación de equivalencia.

Medición local en Linux x86_64, Python 3.13.12 y zlib 1.3.1. Una ejecución por
fila. Los tiempos y las lecturas corresponden a una segunda llamada a
`verify_run` tras construir la entrega. Los bytes de lectura son la suma de
los tamaños de los snapshots solicitados, independientemente de la caché del SO.
RSS es el máximo del proceso entero. El JSON también incluye tiempo de construcción
y, en el piloto actual, tiempos parciales de inventario, lectura, extracción,
índice, segmentos y verificación interna. Estas etapas no abarcan todo el tiempo.

| TXT | Política | Lecturas | Bytes leídos | Validaciones JSONL | Pared / CPU (ms) | RSS (KiB) | Archivos | Gzip total (B) |
|---:|---|---:|---:|---:|---:|---:|---:|---:|
| 4 | Anterior | 20 | 108640 | 16 | 67 / 57 | 35356 | 1 | 967 |
| 4 | Actual | 8 | 43456 | 4 | 39 / 39 | 36556 | 1 | 967 |
| 4 | Actual con 12 KiB | 8 | 43456 | 4 | 63 / 57 | 35484 | 2 | 1179 |
| 12 | Anterior | 60 | 325920 | 48 | 173 / 162 | 35632 | 3 | 2924 |
| 12 | Actual | 24 | 130368 | 12 | 158 / 158 | 35772 | 3 | 2924 |
| 12 | Actual con 12 KiB | 24 | 130368 | 12 | 159 / 153 | 35760 | 6 | 3586 |

Para 12 entradas el mayor segmento bajó de 18984 a 10206 bytes lógicos.
El coste de gzip aumentó 662 bytes al separar archivos. Las repeticiones
sintéticas favorecen la compresión. La reducción de lecturas es reproducible.
Los tiempos y el RSS de esta muestra no justifican estimaciones a gran escala.

## Decisiones por alternativa

- Se mantiene JSONL y la biblioteca estándar. No se incorporan paquetes,
  ejecutables ni licencias adicionales. Los módulos de datos siguen sin exigir
  motores de modelos ni extras de exportación.
- Parquet queda aplazado hasta identificar un consumidor con esquema, nulos,
  orden y proyección concretos y poder medir la lectura independiente.
- DataTrove queda aplazado hasta tener volumen y un cuello de botella que
  justifiquen comparar otro ejecutor con los permisos y la reanudación locales.
- DOC legado, LaTeX, PPTX, MOBI/AZW sin DRM y otros motores necesitan casos
  autorizados y una evaluación por formato de fidelidad, recursos y licencia.
  No se habilitan parsers, macros, compilación, red, OCR ni tratamiento de DRM.
