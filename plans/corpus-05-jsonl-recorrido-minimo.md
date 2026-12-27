# CORPUS-05 — JSONL y recorrido mínimo de TXT a corpus

**Estado:** implementado y verificado offline; límites y decisiones abiertas documentados.

**Fuente:** `CORPUS_PIPELINE_SPEC.md` §2.2, §3, §12–14, §16 y §18, lote 05; `docs/data/integration-map.md`.

**Dependencia:** CORPUS-02 a CORPUS-04 implementados en `mason.data`. Trabajar sobre `feat/corpus-pipeline` y preservar sus cambios sin confirmar.

**Resultado esperado:** API Python y YAML seguro que ejecuten un recorrido local TXT → DocumentIR revisionado → artefactos/manifiestos → JSONL UTF-8 o gzip, con selección explícita y autorizada de `training_corpus` y reportes que cuadren con las entradas.

## Objetivo

Construir el primer flujo vertical utilizable, sin suponer que `mason run`, Task API, tracker o una CLI de datos ya existen. El artefacto `document_ir` conserva el snapshot verificable; el JSONL es una vista textual separada. El inventario del lote 03 y el extractor del lote 04 acreditan integridad técnica, pero no conceden permiso de entrenamiento ni asignan un split.

## Impacto arquitectónico y operaciones de archivos

| Operación | Ruta orientativa | Responsabilidad |
|---|---|---|
| Crear | `mason/data/config.py` | Modelo de configuración acotado, YAML seguro, validación estricta, rutas bajo proyecto y digest de configuración efectiva. |
| Crear | `mason/data/pipelines/` o servicio mínimo equivalente | Orquestar inventario, Source/registro, extractor TXT y resultados por archivo, sin segunda CLI ni runner ficticio. |
| Crear | `mason/data/sources/` o puerto mínimo equivalente | Persistir snapshots DocumentIR por revisión y resolver referencia/hash, sin duplicar `SourceRecord` ni inventar autoridad. |
| Crear | `mason/data/exporters/jsonl.py` | Escritura incremental UTF-8 y gzip, registro textual versionado, límites de documento y salida atómica. |
| Crear | `mason/data/reports/` o módulo mínimo equivalente | Manifiestos tipados para `document_ir` y `training_corpus`, conteos, hashes, diagnósticos y verificación de lectura. |
| Crear | `tests/data/test_pipeline_txt.py`, `docs/data/pipeline-txt.md` | Fixtures sintéticos, API, schemas, comandos, permisos, límites y resultados. |
| Actualizar si se aprueba | `pyproject.toml`, `uv.lock` | Declarar PyYAML directamente si no existe otro YAML seguro compartido. Explicar compatibilidad/licencia y evitar instalar extras de ML para datos. |

Los nombres interiores son orientativos: crear solo módulos con comportamiento real. No modificar `mason.cli`, `merge`, `chat`, `export` de modelos ni el puente constitucional salvo incompatibilidad probada. Mantener `mason.data` importable sin Torch, Transformers o GPU.

## Contrato mínimo a fijar antes de codificar

- Entrada tipada: raíz autorizada, proyecto/run, inventario, `SourceRecord` por archivo y bytes con hash coincidente. No generar permisos o licencia desde una ruta; fuente sin `document_id` no puede producir revisión.
- Política de finalidad: `document_ir` guarda revisión según acceso/retención; `training_corpus` se solicita aparte y requiere `PermissionPurpose.TRAINING` con estado `ALLOWED`, revisión completa y texto no vacío. `allow_remote_processing` sigue independiente. Rechazos y no asignados permanecen en informe, fuera del corpus aceptado de entrenamiento.
- Registro textual JSONL: schema versionado con `id`, `text`, `text_format="plain"` inicial, `source_refs` con revisión exacta, `split_group_id` cuando se conozca y `split` explícito (`null` si no se asignó). Los metadatos no entran en `text`; no añadir títulos inventados, EOS, prompts, campos chat/SFT/DPO ni normalización semántica.
- Manifiestos distintos: `document_ir` referencia snapshots con hash/schema; `training_corpus` referencia shards, finalidad, permisos/política, conteos, tamaños, hashes y estado de split. `split=null` es no asignado y ningún consumidor puede interpretarlo como train por defecto.
- Configuración YAML: parser seguro, claves duplicadas/campos desconocidos/valores OCR rechazados; rutas resueltas bajo raíz autorizada. Versionar y digerir la configuración efectiva; no usar YAML para conceder permisos ausentes en SourceRecord.

## Pasos de ejecución

1. **05.1 — Cerrar schema y ownership.** Fijar tipos de registro JSONL, manifiestos, estado por documento y política de IDs/referencias. Elegir propietario único de snapshots y metadatos; registrar decisión de almacenamiento local y retención mínima en documentación, sin segundo tracker.
2. **05.2 — Configuración segura.** Implementar YAML acotado y API equivalente en Python, validaciones de rutas, cuotas, formatos/finalidad, red denegada y OCR prohibido. Declarar PyYAML directamente solo si se usa y actualizar lock; no depender de su presencia transitiva.
3. **05.3 — Servicio de preparación.** Consumir `inventory` y `PlaintextExtractor` por iteradores acotados; enlazar cada entrada con SourceRecord explícito y comprobar hash, proyecto, estado y revisión. Registrar aceptado, no asignado, rechazado y error técnico por separado; continuar tras errores de documento.
4. **05.4 — Snapshots `document_ir`.** Escribir cada DocumentIR completo con hash y referencia inmutable mediante temporales/rename atómico; verificar roundtrip al leer. No reconstruir IR desde JSONL ni perder revisiones excluidas del entrenamiento por mera deduplicación futura.
5. **05.5 — Selección de vista de entrenamiento.** Aplicar solicitud explícita, permiso `training=allowed`, documento completo y texto válido. Excluir por defecto fuente sin permiso, parcial, vacía o rechazada; nunca inferir train por `split=null`. No implementar deduplicación textual, descontaminación ni splitting automático en este lote.
6. **05.6 — Exportador JSONL/gzip.** Escribir por registro sin cargar todo el corpus, UTF-8 estricto y un JSON por línea; preservar límites de documento. Usar hashes de bytes finales, cierre y publicación atómica. Definir gzip reproducible cuando se requiera digest byte a byte estable.
7. **05.7 — Manifiestos y reportes.** Publicar `document_ir` y `training_corpus` separados, con proyecto, schema, versión de extractor/config, referencias, conteos y hashes. Verificar que informe = descubiertos/aceptados/no asignados/rechazados; producto parcial no se etiqueta completo.
8. **05.8 — Pruebas y documentación.** Fixture end-to-end de varios TXT válidos, uno binario, uno sin permiso, uno vacío/parcial, splits nulos y una revisión alterada. Probar JSONL con `json.loads` línea a línea, gzip, hashes, atomicidad, relectura de snapshots, rutas y YAML hostil. Documentar la API Python real y qué integración queda pendiente.

## Estrategia de pruebas y aceptación

- Un recorrido local TXT produce snapshots DocumentIR verificables y JSONL/gzip cuyo `text` conserva el contenido autorizado, UTF-8 y límites documentales. Cada línea es un objeto completo legible con `json.loads`.
- El corpus aceptado no contiene documentos vacíos, rechazados, parciales no autorizados o sin permiso explícito de entrenamiento. `split=null` queda registrado como no asignado, nunca como train; si no existe política de separación para consumir train, el manifiesto lo indica.
- Los `source_refs`, hashes, `revision_id` y schema se verifican al leer; alterar un shard o snapshot falla, no se corrige silenciosamente.
- Los conteos del manifiesto e informe cuadran con entradas y estados. Un archivo defectuoso no impide reportar los demás; fallos de configuración/sistema se distinguen de rechazos esperados.
- Ejecutar `unittest` de `tests/data` con Python 3.13, prueba de importación ligera y `git diff --check`. No ejecutar modelos, OCR, red ni suite constitucional completa.

## Riesgos y decisiones abiertas

- El lector actual `Source` retiene bytes del documento; establecer cuota y procesamiento incremental por documentos para no anunciar streaming de un archivo individual sin implementarlo.
- No hay Task API, YAML común ni tracker. Si se añade PyYAML, la dependencia es directa y la API de datos debe seguir sin imports ML. No añadir una segunda raíz CLI.
- Permisos, licencias, retención y acceso a snapshots son decisiones de proyecto; una configuración no puede fabricar autorización. Un manifiesto con split nulo no habilita entrenamiento automático.
- Compresión, escrituras interrumpidas y reanudación completa requieren pruebas de atomicidad y límites explícitos; checkpoints y workers robustos pertenecen a lotes posteriores.

## Criterio de terminado

Se acepta CORPUS-05 cuando la API Python ejecuta TXT → snapshot DocumentIR → JSONL desde configuración validada, conserva procedencia y revisión, publica manifiestos separados con hashes y conteos correctos y no filtra documentos no autorizados. La CLI/Task API solo se integra si ya existe un runner compartido real.

## Evidencia de ejecución

- Se añadieron `mason/data/config.py`, `mason/data/sources/store.py`, `mason/data/exporters/jsonl.py`, `mason/data/reports/{io,manifests,run_report}.py`, `mason/data/pipelines/txt.py` y las exportaciones ligeras de `mason/data/__init__.py`. `pyproject.toml` y `uv.lock` declaran `pyyaml>=6.0.3` como dependencia directa; `uv lock --check` resolvió el lock sin cambios y el import de `mason.data` no carga `yaml` ni dependencias ML.
- La API real es `load_config_data`/`load_config_yaml` + `run_pipeline`/`run_pipeline_yaml`, con `PipelineConfig.effective_sha256`, `SplitAssignment`, `SnapshotStore`, `JsonlExporter`, `iter_jsonl_records`, manifiestos tipados y `verify_run`. La configuración `1.1` usa SafeLoader estricto, rechaza anclas/alias/claves duplicadas/mezclas, campos desconocidos, OCR/visión/red y rutas fuera de la raíz autorizada; no concede permisos.
- El recorrido integra `inventory` y `PlaintextExtractor`, persiste snapshots por `revision_id` en `<storage_root>/sources/projects/<project_id>/revisions/`, separa `document_ir` de `training_corpus`, exige `PermissionPurpose.TRAINING` con `ALLOWED` para exportar, conserva rechazos/no asignados en reportes, serializa `split=null` como `unassigned` y nunca lo infiere `train`. Los manifiestos enlazan hashes y revisiones; `verify_run` valida snapshots, shards, referencias exactas y reconciliación de conteos.
- Pruebas nuevas en `tests/data/test_pipeline_txt.py` (fixtures sintéticos de varios TXT, binario, alias, vacío, parcial, sin permiso/denegado, `split=null`, gzip determinista, JSONL/UTF-8, atomicidad, detección de alteraciones, YAML/ rutas hostiles e import ligero). Comando ejecutado: `PYTHONPATH=/home/robe/.cache/uv/archive-v0/Td1RO9vkBBP23olNbgxd3 /home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 -m unittest discover -s tests/data -v` — 39 pruebas superadas (incluye CORPUS-02 a CORPUS-04). Se comprobó `python3.13 -c "import mason.data"` sin cargar modelos/CLI y `git diff --check` sin errores.
- Documentación observable en `docs/data/pipeline-txt.md`. Límites: no hay CLI de datos, Task API, tracker, reanudación/checkpoints, retención/gc, deduplicación textual, normalización de lote 06, PDF/OCR/red/modelos ni suite constitucional; un archivo individual se lee acotado en memoria aunque el exportador escriba incrementalmente. No se hizo commit ni push.

## Auditoría independiente posterior

- Se reprodujo una carrera entre escritores de snapshots: la comprobación previa seguida de `os.replace` podía sustituir una revisión publicada por otro proceso. La publicación usa ahora enlace duro atómico sin reemplazo y comprueba el contenido si otro escritor se adelantó; la prueba enfocada primero falló y después pasó. Requiere soporte local de enlaces duros.
- Python 3.13 con PyYAML 6.0.3: 40 pruebas de `tests/data` superadas; `uv lock --check`, importación ligera sin `yaml`, `torch` ni `transformers`, y `git diff --check` superados.
- **Corregido:** `SnapshotStore` exige `project_id` y almacena nuevas revisiones en un directorio específico de proyecto. La API rechaza referencias y escrituras de otro proyecto; `load` solo consulta el espacio propio. Referencias antiguas siguen verificables con `read` y el proyecto correcto, sin migración automática. Es aislamiento lógico local, no autenticación ni permisos de disco. Véase `docs/data/pipeline-txt.md` para compatibilidad y límites.
- Verificación final tras el aislamiento: 44 pruebas de `tests/data` superadas con Python 3.13 y PyYAML 6.0.3, incluido acceso cruzado, referencia y manifiesto anteriores, enlaces simbólicos y publicación concurrente. También pasaron `uv lock --check`, importación ligera sin `yaml`, `torch` ni `transformers` y `git diff --check`. No se ejecutó la suite constitucional ni se realizó commit o push.
