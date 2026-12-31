# CORPUS-25 · Ejecución local recuperable

La sección opcional `data_curation.execution` habilita el diario, la caché de extracción y la publicación por segmentos. Sin ella permanece el recorrido histórico, incluido el rechazo de una ejecución existente. `checkpoints: true` por sí solo reutiliza extracciones.

```yaml
data_curation:
  execution:
    workers: 0
    segment_records: 128
```

```python
from mason.data import run_pipeline, verify_run
from mason.data.pipelines.progress import execution_status
from mason.data.reports.run_report import query_outcomes

result = run_pipeline(config, run_id="lectura", sources=sources, splits=splits)
status = execution_status(config, "lectura")
report = verify_run(result.run_dir, config.project.storage_root)
failures = list(query_outcomes(result.run_dir, config.project.storage_root,
                               stage="selection", reason="PROTECTED_CONTENT"))
```

`query_outcomes` filtra por etapa del motivo, ruta de informe o motivo principal y devuelve estado, ruta, formato, etapas y código. No devuelve texto ni detalles de excepciones. Las rutas siguen siendo datos locales restringidos. Para nombres sensibles activar privacidad. Las métricas variables del último intento quedan fuera de la identidad de registros y shards. El estado registra milisegundos hasta la última transición, entradas procesadas, extracciones reutilizadas y segmentos reutilizados. Tras una muerte abrupta el contador en el último cambio de etapa puede quedar atrasado respecto de los recibos individuales.

## Recuperar una interrupción

1. Comprobar si existe la entrega final en `output_root/<run_id>`. Si existe, aplicar `verify_run`. Un fallo de confirmación del índice se recupera con `IdentityIndex.rebuild` sobre la entrega verificada. Un corte entre el renombrado y la última transición puede dejar el diario en `publishing`. La entrega verificada se conserva.
2. Si falta la entrega, consultar `execution_status`. Repetir la misma llamada con `resume=True`. También está disponible en `run_pipeline_yaml`. Una llamada ordinaria no ocupa un directorio ya reservado. Una carpeta ajena, un enlace, otro escritor, una referencia confirmada dañada o una identidad diferente impiden continuar.
3. Si cambiaron fuentes, catálogo, configuración, permisos, particiones, código o versiones, usar un nuevo ID. Ante un conflicto terminal corregir los insumos y usar otra ejecución. No modificar el diario para forzar la reanudación. Mantener protegidos los directorios privados y cualquier copia de seguridad.

El diario versión 1 se aloja en `output_root/.mason-<run_id>`. Un bloqueo de directorio identifica al coordinador activo. Se congelan digests de inventario, registros, versiones y asignaciones. Hay recibos por ruta opaca y segmento. Se verifican snapshots, se vuelven a leer las fuentes y se repiten normalización, calidad, privacidad y selección. La clave de caché incluye el código de datos y contratos, versiones de Python y dependencias, configuración, fuente y ruta. Reparaciones pendientes, extracciones parciales y configuraciones con fallback PDF quedan fuera de la caché. El ejecutable externo de reparación no tiene identidad reproducible garantizada. La reanudación exige que coincidan los artefactos registrados.

El tope opcional `segment_bytes` mide líneas JSONL completas antes de comprimir. Consultar [límites y mediciones](scale.md). Cada segmento cerrado se confirma por digest físico, conteos y digest de las líneas lógicas. La reanudación coteja esas líneas al reproducir la selección y conserva el archivo confirmado. Un temporal incompleto se descarta y el segmento sin recibo se vuelve a escribir entero. También se reconstruyen los informes. Se verifica la entrega provisional antes del renombrado sin reemplazo. Conservar el diario y la caché bajo la política local. No hay purgas automáticas, recuperación de un diario inicial nunca escrito ni garantía contra administradores que sustituyan todo el almacenamiento.

## Recursos y cancelación

Se requiere Linux con `flock`, `renameat2(RENAME_NOREPLACE)` y almacenamiento local que admita sincronización y renombrado dentro del mismo sistema de archivos. No se ha validado almacenamiento distribuido ni pérdida de alimentación. La caché y los snapshots se comparten entre ejecuciones del proyecto. Los temporales de un proceso muerto en esos almacenes externos requieren revisión independiente.

| Opción | Predeterminado | Intervalo |
|---|---:|---:|
| `workers` | 0 | 0–8 |
| `segment_records` | 128 | 1–100000 |
| `segment_bytes` | Sin límite adicional | 1–2⁶³ − 1 |
| `timeout_seconds` | 120 | 1–86400 |
| `memory_mib` | 1024 | 128–65536 |
| `file_mib` | 256 | 1–65536 |
| `handles` | 128 | 32–4096 |

Cero ejecuta en serie sin límites de proceso adicionales. Con uno o más se usa un proceso nuevo por entrada, por lotes acotados y con orden de inventario. Usar una entrada Python protegida por `if __name__ == "__main__"`. Los límites adicionales son por proceso de extracción y acotan reloj, CPU, espacio virtual, tamaño de cada archivo y descriptores. No acotan el total del proyecto ni el coordinador. Los verificadores leen un snapshot por registro. El inventario, los grupos, los informes y las referencias siguen en memoria. Un error ordinario de documento se informa por separado. Un fallo de almacenamiento, de proceso o de coherencia detiene la entrega recuperable.

`cancel` acepta una función sin argumentos, por ejemplo `evento.is_set`. La cancelación se comprueba entre operaciones y durante la espera de procesos. Una operación en serie en curso puede terminar antes de observarla. Se abortan escritores incompletos y se cierran los procesos activos. Una cancelación voluntaria permite reanudar.

El puerto constitucional `RunStore` admite estados de ejecución y referencias, pero no confirma los límites de un shard ni coordina su renombrado con las escrituras locales. El diario es interno de curaduría. No se añadió un tracker ni se cambiaron los contratos constitucionales.

Medir en procesos independientes con `.venv/bin/python -m tests.data.execution_benchmark 0` y `.venv/bin/python -m tests.data.execution_benchmark 2`. Las cifras sintéticas del plan 25 incluyen la verificación. El máximo de procesos hijos no representa la suma de memoria simultánea.
