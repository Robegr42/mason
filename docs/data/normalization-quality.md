# Normalización conservadora y calidad básica

La política opt-in de perfiles, métricas por hoja/página e idioma local de CORPUS-20 está documentada en [quality-profiles.md](quality-profiles.md). El contrato básico descrito aquí sigue vigente cuando no se configura `data_curation.quality`.

CORPUS-06 añade dos servicios locales e independientes sobre `DocumentIR`:

- `mason.data.normalization` aplica reglas textuales conservadoras por tipo de bloque y, solo si cambia el texto, crea una revisión derivada trazable. No escribe snapshots ni modifica el documento de entrada.
- `mason.data.quality` mide características Unicode, de cobertura y de estructura, separa `extraction_quality` de `content_quality` y produce una decisión explícita con razones.

El recorrido TXT de `mason.data.pipelines.txt` invoca ambos servicios entre la extracción y la selección de vistas. La normalización no sustituye al extractor: no repite normalización LF, reparación de mojibake, decodificación ni OCR. Tampoco altera permisos, splits ni autorización de entrenamiento; esas comprobaciones siguen en el exportador del lote 05.

## Normalización

API pública:

```python
from mason.data import normalize_document

result = normalize_document(document)
print(result.report.changed, result.report.changes)
normalized = result.document
```

El perfil soportado es `general_conservative` (`CONSERVATIVE_PROFILE`). `rules_metadata()` devuelve las reglas versionadas y `rules_digest()` su SHA-256 canónico. Las reglas se aplican en orden fijo solo a bloques con tipo explícito de prosa:

| Regla | Versión | Perfil | Motivo | Efecto |
|---|---|---|---|---|
| `control-cleanup` | `1.0` | `prose` | `unnecessary-controls` | Elimina controles C0/C1 no permitidos. Conserva `\t`, `\n`, `\f` y `\r`; no convierte saltos de línea. |
| `unicode-nfc` | `1.0` | `prose` | `canonical-composition` | Aplica NFC. No usa NFKC, lowercase, corrección ortográfica ni normalización de compatibilidad. |
| `collapse-space-runs` | `1.0` | `prose` | `ascii-space-runs` | Colapsa runs de espacios ASCII entre caracteres no blanco a un espacio. Conserva indentación inicial y tabuladores internos. |
| `trim-trailing-whitespace` | `1.0` | `prose` | `trailing-whitespace` | Retira espacios y tabuladores al final de cada línea y del texto. |

Los bloques con tipo explícito de prosa (`paragraph`, `heading`, `title`, `prose`, `list_item`, `quote`, `caption`, `footnote`) usan ese perfil. El bloque genérico `text` del extractor TXT no declara si contiene prosa, código o versos: sin evidencia de tipo no recibe NFC, limpieza de controles ni cambios de espacios y queda en perfil `protected`. Cualquier otro tipo (`text`, `code`, `math`, `equation`, `table`, `verse`, `unknown`, futuros tipos estructurados o tipos no reconocidos) queda en perfil `protected` con razón `protected-block-kind` y se conserva sin cambios. Un documento parcial se abstiene por completo (`profile: abstained`, `reason: document-partial`).

Se preservan acentos, scripts no latinos, emoji, secuencias ZWJ/ZWNJ, marcas bidi legítimas, NBSP y soft hyphen. En bloques protegidos también se conservan exactamente los espacios múltiples, la indentación, la composición Unicode y los controles. Las reglas no unen párrafos, no eliminan guiones, cabeceras ni notas y no reinterpretan el contenido. Cada aplicación registra `block_id`, `block_kind`, regla, versión, cantidad, razón, longitud antes y después. Ni el reporte ni el diagnóstico `NORMALIZATION_APPLIED` incluyen el texto fuente.

### Revisión derivada y linaje

Si no hay cambios de texto, `normalize_document` devuelve el mismo objeto `Document` y la misma revisión; no fabrica revisiones ni snapshots. Si hay cambios:

- Los bloques conservan `block_id`, procedencia, localizadores y estructura; solo cambia su texto cuando alguna regla lo modifica.
- Se recalcula `derived_sha256` con `mason-leaves-1` sobre las hojas resultantes.
- La nueva `DocumentRevision` tiene `parent_revision_id` igual a la revisión de entrada, `extractor_name: normalization`, `extractor_version: 1.0`, `config_sha256` con el perfil, digest de reglas y configuración padre, y un `revision_id` determinista que incluye el padre y el nuevo digest.
- El snapshot derivado usa `ir_schema_version: 1.1` y añade el diagnóstico `NORMALIZATION_APPLIED` conservando los diagnósticos previos.
- El documento original y su snapshot no se modifican. Un span de la revisión padre no se resuelve contra la revisión derivada; sigue resolviéndose contra el padre exacto.

Una segunda aplicación sobre el resultado ya normalizado devuelve el mismo documento sin cambios. La revisión derivada también es determinista para la misma entrada y reglas.

`NormalizationReport` (`schema_version: 1.0`) expone `profile`, `rules_sha256`, `changed`, `document_partial`, `input_revision_id`, `output_revision_id`, `parent_revision_id`, `changes` y el perfil de cada bloque. Admite `to_dict()` y `from_dict()` estrictos.

## Calidad básica

API pública:

```python
from mason.data import evaluate_quality

report = evaluate_quality(document, normalization_report=result.report)
print(report.decision, report.reason_codes)
diagnostic = report.diagnostic()
```

`evaluate_quality` no modifica el documento. `measure_document()` devuelve las métricas crudas. El reporte (`schema_version: 1.0`) contiene:

- `extraction_quality`: caracteres, bloques con texto/parciales/vacíos, contadores y ratios de U+FFFD, PUA, NUL, controles no permitidos, marcadores `(cid:N)`, marcas bidi y ZWJ/ZWNJ; categorías Unicode; distribución de scripts por letras; cobertura estructural (`blocks_total`, `blocks_with_text`, `partial_blocks`, `empty_blocks`, `text_ratio`, `complete`), páginas observadas y bloques sin página; resumen de cambios de normalización y códigos de diagnósticos de extracción. La ratio de cobertura de página es `null` porque `DocumentIR` no declara un total de páginas; no se infiere a partir de caracteres.
- `content_quality`: evaluación de aptitud para finalidad/perfil explícitamente abstenida. `evaluated` es `false`, las métricas de ajuste al perfil, calidad lingüística, relevancia y puntuación global son `null`, `not_applicable` enumera esos campos y `orientative_score` es `null` con `score_calibrated: false`. No se aplican umbrales ni puntuaciones no calibradas.
- `decision`, `reason_codes`, `blockers`, `warnings`, `abstentions` y `content_required`. `to_dict()` incluye `calibrated: false`.

Decisiones:

- `reject`: existen fallos técnicos críticos: cobertura material incompleta/parcial, texto ilegible o vacío, U+FFFD asociado a diagnóstico `REPLACEMENT_CHARACTER`, Unicode inválido, NUL/controles no permitidos (también si un `control-cleanup` de prosa los eliminó del derivado y constan en `normalization_report` o en `NORMALIZATION_APPLIED`), CID no resuelto o diagnóstico de extracción `error`/`fatal`.
- `abstain`: no hay certeza suficiente, por ejemplo U+FFFD sin diagnóstico de procedencia del extractor (`REPLACEMENT_CHARACTER_ORIGIN_UNDETERMINED`), o el llamador exige calidad de contenido (`require_content_quality=True`, razón `CONTENT_QUALITY_ABSTAINED`). Una abstención no acepta automáticamente.
- `review`: hay advertencias no críticas como PUA, `SUSPECT_ENCODING`, `MOJIBAKE_REPAIRED` o `UTF8_DECODE_FAILED`; requiere revisión humana.
- `accept`: no hay bloqueadores, abstenciones ni advertencias. La calidad alta no concede permiso de entrenamiento ni licencia; el exportador sigue comprobando permiso y split.

Los ratios son `null` si no hay caracteres; los campos no aplicables nunca se representan como cero. `report.diagnostic()` genera un código estable según la decisión (`QUALITY_ACCEPTED`, `QUALITY_REVIEW_REQUIRED`, `QUALITY_REJECTED`, `QUALITY_ABSTAINED`) con el reporte serializado en `details.quality`, sin texto fuente.

## Integración en el recorrido TXT

Por cada extracción completa:

1. Se aplica `normalize_document` antes del texto de la vista y antes de escribir snapshots. El bloque genérico `text` del extractor TXT queda protegido: conserva código, versos, espacios y composición exactos, y no produce revisión derivada. Un extractor que declare tipos explícitos de prosa sí produce una revisión derivada cuando cambia el texto.
2. Se aplica `evaluate_quality` sobre el documento seleccionado con su `NormalizationReport`. El diagnóstico de calidad se añade a la entrada de reporte y al reporte de diagnósticos. Si `control-cleanup` eliminó controles de un bloque de prosa, la calidad sigue bloqueando con `CONTROL_CHARACTER` aunque el texto derivado ya no los contenga.
3. Si hay revisión derivada, se guarda primero el snapshot padre de la extracción y después el derivado; el manifiesto `document_ir`, `source_refs` y el JSONL apuntan a la revisión derivada. Ambos snapshots quedan en `SnapshotStore`, pero solo la revisión seleccionada entra en el manifiesto del run. Sin cambios no se fabrica derivado ni se duplica el snapshot.
4. Estados del recorrido:
   - `reject` de calidad en documento completo: entrada `rejected` con motivo `QUALITY_REJECTED`, sin snapshot ni exportación.
   - `review` o `abstain`: entrada `not_assigned` con motivo `QUALITY_REVIEW_REQUIRED` o `QUALITY_ABSTAINED`, snapshot conservado y fuera de `training_corpus`.
   - El flujo parcial existente conserva su motivo `PARTIAL_DOCUMENT` y su comportamiento; la normalización se abstiene en documentos parciales.
   - `accept`: sigue la selección normal de vista, permiso `training`, split explícito y exportación.

El reporte de calidad se consulta en `reports/diagnostics.jsonl` (detalle de `QUALITY_*`) y `reports/documents.jsonl`. No se añadieron campos a los schemas 1.0 de reportes/manifiestos ni se cambiaron los digests de configuración. La configuración sigue siendo válida sin claves nuevas; no existe opción para desactivar la prohibición de OCR.

### Configuración y OCR

La validación estricta existente rechaza cualquier clave o valor que solicite OCR o reconocimiento visual antes de inventariar o llamar al extractor. Además de `ocr`, `ocr_enabled` y `use_ocr`, se rechazan variantes con tokens como `vision`, `tesseract`, `pytesseract`, `easyocr`, `paddleocr`, `ocrmypdf`, `trocr`, `doctr`, `recognition` o `recognizer` con `OCR_FORBIDDEN`. No hay fallback OCR ni ruta de activación.

## Verificación

Comandos ejecutados con Python 3.13 y PyYAML en caché:

```sh
PYTHONPATH=/home/robe/.cache/uv/archive-v0/Td1RO9vkBBP23olNbgxd3 \
/home/robe/.local/share/uv/python/cpython-3.13-linux-x86_64-gnu/bin/python3.13 \
  -m unittest discover -s tests/data -v
```

Resultado: 59 pruebas superadas (44 preexistentes de CORPUS-02 a CORPUS-05 y 15 nuevas de CORPUS-06). Se cubren reglas por bloque, NFC, controles/espacios, emoji/ZWJ/bidi/CJK, tipos protegidos incluido `text`, preservación de código/versos y espacios en TXT genérico, normalización de prosa tipada con revisión derivada e idempotencia, controles eliminados que siguen bloqueando calidad, abstención parcial, linaje/hashes, no reanclaje de spans, métricas/nulls, fallos críticos, separación de contenido, revisión/rechazo en pipeline y rechazo OCR antes del extractor. No se ejecutó la suite constitucional, no se descargaron modelos y no se usó red.

## Límites y decisiones abiertas

- No hay modelo lingüístico, detector de idioma, OCR, corrección ortográfica, unión de líneas/guiones ni eliminación de ruido de layout. No se aplica NFKC global.
- El extractor TXT entrega un solo bloque `text` sin clasificación de contenido; no distingue prosa de código, versos o tablas dentro de un TXT. Ese bloque genérico permanece protegido y sin reglas de prosa; solo los bloques que un extractor declare explícitamente como prosa se normalizan. Clasificación de contenido y perfiles avanzados quedan para lotes posteriores.
- La cobertura se mide a nivel de hojas y páginas observadas; no hay total declarado de páginas ni cobertura calibrada por formato. La calidad de contenido permanece en abstención explícita sin gold humano ni adaptador lingüístico.
- No hay umbral numérico calibrado ni puntuación global. Los códigos de razón y reglas son versionados para futuras ampliaciones.
- Los snapshots derivados y padres comparten el almacén inmutable del lote 05; no existe política de retención, recolección de basura ni migración de revisiones. El reporte de calidad se conserva como diagnóstico en los reportes existentes, no como artefacto separado.
- No se añadió configuración de perfiles, CLI de datos, Task API, tracker ni permisos nuevos.
