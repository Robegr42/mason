# CORPUS-15: recuperación CID determinista

CORPUS-15 añade recuperación local y opt-in de texto PDF en
`mason/data/extractors/pdf_recovery.py`, integrada en `PdfExtractor` antes de
la abstención por `material_loss` de CORPUS-14. Solo sustituye texto cuando
cada código original tiene una ruta verificable hacia Unicode con la fuente y
el mapa exactos. No ejecuta OCR, renderizado, modelos, red ni procesos
externos, no adivina Unicode por frecuencia o contexto y no reescribe el PDF
original.

Sin activar la opción, el texto, los diagnósticos, `PDF_COVERAGE` 1.2, la
calidad, las revisiones y `verify_run` de CORPUS-12 a CORPUS-14 permanecen
sin cambios.

## Activación y compatibilidad

La opción vive en la configuración PDF existente y exige el diagnóstico de
caracteres:

```yaml
data_curation:
  extraction:
    formats: ["pdf"]
    pdf:
      character_diagnostics: true
      character_recovery: true
      max_stream_bytes: 16777216
      max_output_chars: 16777216
```

- `character_recovery` es un booleano; por defecto es `false`. Un valor no
  booleano o `character_recovery: true` con `character_diagnostics` falso
  produce `CONFIG_INVALID`. También se rechaza en `PdfExtractionConfig`,
  `PdfExtractor` y `PdfExtractor(...)` con `ValueError` cuando corresponde.
- Con la opción inactiva no aparece en `effective_dict()`, no cambia el
  digest de configuración y no se ejecuta el resolver.
- Activada, entran en `DocumentRevision.config_sha256` la política
  `pdf-recovery-1`, el esquema `1.0`, la versión del resolver `1.0`, la
  versión `local-truetype-cmap-1.0` del analizador de `cmap` TrueType, los
  mapas soportados, la ausencia de dependencia `fontTools` y todas las
  cuotas de `pdf_recovery.limits()`.
- El informe público de CORPUS-14 se conserva tal cual (sin texto). El
  inspector expone al resolver, solo en memoria, una evidencia inmutable
  ordenada con operaciones de texto, códigos originales, recurso, huella de
  fuente y eventos `ActualText`; el extractor la libera por página.
- La decisión pública queda en un diagnóstico adicional
  `PDF_CHARACTER_RECOVERY` y en `PDF_COVERAGE` esquema `1.3`, con resumen
  `characters.pages_recovered`/`pages_with_unresolved_material_loss` y un
  objeto `recovery` versionado. Ningún diagnóstico ni resumen copia texto
  recuperado, texto candidato, cadenas `ActualText` ni códigos de caracteres
  completos.

## Evidencia y mapas soportados

El resolver (`PDFCharacterResolver`) expone candidatos inmutables
`RecoveryCandidate` con unidades de evidencia que registran para cada tramo:
códigos originales con longitud, recurso, huella de fuente, mapa aplicado,
digest del mapa y digest de salida, además de un digest canónico global de
evidencia. El informe público solo muestra conteos, razones estables,
identidades/digests y versiones.

Prioridad y familias admitidas en este lote:

| Ruta | Evidencia exigida | Límites/condiciones |
|---|---|---|
| `to_unicode` | `ToUnicode` CMap válido y sin conflictos; cubre el código exacto (incluidos códigos de 1 a 4 bytes, `bfchar`, `bfrange` y ligaduras de varias unidades Unicode). | Estado `invalid`/`ambiguous`/`unknown` con `usecmap` no se completa con otro mapa. Un `ToUnicode` parcial solo se completa si otra ruta verificable cubre los códigos faltantes. |
| `actual_text` | `ActualText` no vacío sobre contenido marcado que envuelve al menos una operación de texto con códigos originales conocidos. | Se emite una vez por tramo; tramos vacíos, códigos no resueltos o `ActualText` anidados/sin códigos se abstienen. |
| `encoding` | Fuente simple con codificación estándar/nombrada válida y/o `/Differences` resuelto con la tabla estática local de nombres de glifo de `pypdf`. | `Differences` no resueltas o codificación inválida no se adivinan. La fuente `ToUnicode` inválida no se sustituye silenciosamente. |
| `embedded_truetype_cmap` | `Type0` con descendiente `/CIDFontType2`, `Encoding` `/Identity-H`/`/Identity-V` o CMap incrustado válido con correspondencia `code -> CID`, `CIDToGIDMap` `/Identity` o ausente (identidad por especificación PDF) o stream explícito, `FontFile2` incrustado y `cmap` Unicode local con GID inverso inequívoco. | El parser TrueType propio y acotado soporta `cmap` formatos 0, 4, 6 y 12 (plataforma 0 o plataforma 3/1 y 3/10). Un GID que corresponde a varios Unicode es ambiguo y se abstiene. `CIDFontType0`/CFF, `FontFile3`, `CIDToGIDMap` inválido, CMaps predefinidos CJK distintos de Identity y `cmap` sin Unicode no se soportan. |

`Identity-H`/`Identity-V` y el número CID nunca se interpretan por sí mismos
como Unicode. Un CMap inválido, conflictivo, truncado o con `usecmap` no
disponible permanece incierto. Un PUA mapeado explícitamente es válido; se
conserva sin prohibirlo por rango. Un mapa estructuralmente válido pero
semánticamente erróneo no se corrige por intuición.

### Decisión sobre `fontTools`

Se evaluó `fontTools` 4.62.1/4.63.0 (MIT, Python >=3.10, disponible en la
caché local solo para CPython 3.14 en esta máquina) como extra opcional. No se
añadió a `pyproject.toml` ni a `uv.lock`: el primer lote cubre la familia
TrueType verificable (`FontFile2`/`cmap` Unicode) con un parser local
acotado, sin importar ni cargar `fontTools`, manteniendo el import ligero, el
lock offline y un único modelo de cuotas deterministas sin subprocesos.
Quedan fuera CFF/`CIDFontType0`, `FontFile3`, colecciones TTC/OTTO y
reparación estructural (CORPUS-16 o lotes posteriores). Si en el futuro se
admite una familia que justifique `fontTools`, deberá evaluarse de nuevo con
límites de memoria/tiempo y, si no hay cancelación en proceso verificable,
aislamiento en subproceso.

## Reconstrucción, comparación y fallo conservador

- El resolver recorre los eventos en el orden de los operadores de contenido
  (`Tj`, `TJ`, `'`, `"` y `BDC`/`MC`/`EMC`), separando códigos con el
  `codespace` existente. Conserva ligaduras y secuencias Unicode válidas sin
  normalizar ni inventar espacios, saltos o geometría. Un `ActualText`
  sustituye el contenido de su tramo una sola vez.
- Si falta un mapa, hay códigos fuera de `codespace`, una fuente no es
  reversible, se agota una cuota o el resultado contiene U+FFFD, controles no
  permitidos, sustitutos o el patrón literal `(cid:n)`, la página se abstiene.
  No se completa con frecuencia de palabras, modelos, OCR ni imágenes.
- La comparación con candidatos existentes es explícita:
  - Si el candidato seleccionado coincide con el texto reconstruido salvo
    espacios en blanco, se conserva el texto del candidato con su espaciado
    razonable ya existente y se registra la alineación;
  - si el candidato contiene señales de artefacto (`(cid:n)`, U+FFFD,
    controles o PUA) y difiere, se reemplaza por el texto reconstruido;
  - si un candidato limpio difiere del reconstruido, se abstiene con
    `candidate_divergence_unexplained`;
  - con fallback activo se comparan todos los candidatos limpios competidores;
    cualquier divergencia no explicada fuerza abstención
    (`competing_candidate_divergence`). Nunca se mezclan fragmentos de
    motores ni se elige por longitud.
- El resolver solo se ejecuta sin error de extracción de página cuando la
  opción está activa y el diagnóstico de caracteres señala pérdida material o
  el candidato quedó vacío con operadores de texto. Un `Form XObject` no
  recorrido, recursos inaccesibles, límites de inspección o una página no
  disponible bloquean la recuperación de esa página.
- Si la recuperación se abstiene, se mantiene el comportamiento de
  CORPUS-12/13/14: la página queda `uncertain` con
  `PDF_CHARACTER_MAPPING_UNCERTAIN` (y el motivo de recuperación en
  `details.recovery_reason` cuando aplica), el documento sigue el gate
  `allow_partial_documents` y nunca se exporta una página incierta. Si no hay
  ninguna página aceptable el documento termina `FAILED`.

## Procedencia, cobertura, calidad y verificación

- El bloque recuperado conserva el motor/versión originales del candidato
  seleccionado (`engine`, `engine_version` en `Block.attributes` y
  `Provenance.attributes`) y añade linaje de transformación en
  `Provenance.attributes.recovery` y `Block.attributes.recovery`:
  `engine="pdf-character-recovery"`, `engine_version="1.0"`,
  `policy_version="pdf-recovery-1"`, `source_engine`,
  `source_engine_version`, `maps` y `evidence_sha256`. El bloque marca
  `recovered: true`. El original no se modifica.
- `PDF_COVERAGE` pasa a esquema `1.3` solo con recuperación activa. Añade
  `characters.pages_recovered`, `characters.pages_with_unresolved_material_loss`,
  un resumen `recovery` y, por página recuperada, `recovered: true` con
  política, versión, mapas y digest de evidencia, sin texto.
- `PDF_CHARACTER_DIAGNOSTICS` conserva la inspección original y pasa a
  severidad `INFO` cuando todas las páginas con `material_loss` original
  quedaron recuperadas y no hay límites; de lo contrario sigue `WARNING`.
  `PDF_CHARACTER_RECOVERY` es `INFO` sin abstenciones y `WARNING` si alguna
  página se abstuvo o agotó cuotas.
- La evaluación de calidad de `mason/data/quality/service.py` sigue los
  diagnósticos: si el único bloqueo era la pérdida de mapa ya resuelta y el
  texto recuperado no presenta artefactos, la revisión ya no queda retenida
  por `PDF_CHARACTER_DIAGNOSTICS`. Para páginas recuperadas, la comprobación
  de `(cid:n)` literal usa las señales posteriores a la recuperación solo si
  el diagnóstico `PDF_CHARACTER_RECOVERY` tiene política `pdf-recovery-1`;
  sin recuperación o ante diagnóstico ausente se mantiene el comportamiento
  histórico. Los PUA explícitos siguen generando aviso, no borrado. Permisos,
  `split`, `split_group_id`, snapshots y `verify_run` no cambian.
- Con fallback activo, `pages[].candidate` de CORPUS-14 sigue registrando el
  motor original elegido; `fallback.attempted_pages` no se altera y el
  linaje `recovery.source_engine` deja explícito de qué candidato se partió.
- Si CORPUS-16 reparó estructuralmente el PDF, el diagnóstico, el fallback y
  la recuperación operan sobre los bytes reparados realmente usados; la
  revisión conserva `source_sha256` original y añade `source_repair` en
  procedencia junto a `recovery`. Ver [pdf-repair.md](pdf-repair.md).

## Límites y seguridad

Son deterministas, sin reloj ni carga de máquina, y entran en el digest de
configuración:

- Códigos originales: 4 bytes por código (reutiliza `MAX_CODE_BYTES` de
  CORPUS-14); hasta 200.000 códigos por página (`max_page_codes`) y
  1.000.000 de caracteres decodificados por página (`max_page_chars`, acotado
  además por `extraction.pdf.max_output_chars`).
- Streams de fuente: `FontFile2` hasta 256 KiB y `CIDToGIDMap` hasta 256 KiB
  (`max_font_stream_bytes`, `max_cid_map_bytes`), siempre acotados por
  `max_stream_bytes` de la configuración PDF; hasta 65.536 entradas CID
  (`max_cid_entries`).
- Tabla TrueType: 128 tablas, 64 subtablas `cmap`, 8.192 segmentos de
  formato 4, 8.192 grupos de formato 12 y 65.536 entradas Unicode
  (`max_font_table_count`, `max_cmap_subtables`, `max_cmap_segments`,
  `max_cmap_groups`, `max_cmap_entries`).
- Caché por documento: 64 entradas y 16 MiB de streams de fuente
  (`max_font_cache_entries`, `max_font_cache_bytes`), indexada por huella de
  recurso (que incluye hashes SHA-256 acotados de `Encoding`, `ToUnicode`,
  `CIDToGIDMap`, descriptor y `FontFile2`), política y versión del resolver;
  nunca por nombre de subconjunto. Agotar la caché se convierte en
  `recovery_cache_limit` y abstención.
- Se conservan todas las cuotas de inspección de CORPUS-14 (fuentes por
  página/documento, operaciones de contenido, apariciones de código, CMap,
  `Differences`, pila gráfica y `ActualText`) y los límites de `pypdf`.
- No se usan expresiones regulares sobre streams de fuente, no se descomprimen
  tablas adicionales, no hay escritura temporal del PDF ni acceso a red. La
  ausencia de `fontTools` evita cargar un analizador de fuentes externo; si se
  añadiera más adelante una familia CFF, habría que revisar el aislamiento.

Medición local orientativa con un fixture sintético mínimo de una página con
fuente TrueType embebida (Python 3.13.12, 50 extracciones completas):
~6,6 ms por extracción y RSS máximo del proceso de prueba ~44 MiB (incluye
intérprete, `pypdf` y carga del fixture). No es un benchmark de producción ni
se afirma rendimiento/memoria sobre corpus PDF real hostil; si se admiten
PDFs no confiables a gran escala o familias con `fontTools`, debe medirse y
revisarse el aislamiento temporal/por proceso.

## Pruebas y verificación

`tests/data/test_pdf_recovery.py` cubre con fixtures sintéticos propios:

- `ToUnicode` válido con códigos de 1–4 bytes, ligaduras, CJK horizontal y
  vertical y sustitución de artefacto del candidato con ruta de evidencia,
  código original y linaje exactos;
- `ActualText` con `ToUnicode` ausente, `/Differences` simple y dos subconjuntos
  con el mismo `/BaseFont` pero huellas/mapas distintos;
- fuente TrueType embebida con `Identity-H`, `CIDToGIDMap` stream, `cmap`
  formatos 4 y 12 y completado de `ToUnicode` parcial solo con mapa
  verificable;
- `ToUnicode` conflictivo, `usecmap` no disponible, `Identity-H` sin mapa,
  GID ambiguo/ausente, CFF/`FontFile3` no soportado, `Differences` sin
  resolver, PUA legítimo, `(cid:n)` literal, códigos fuera de presupuesto,
  límites de `cmap` y divergencia limpia de candidato;
- integración con fallback (candidato único, divergente y competidor limpio),
  configuración/digest, pipeline con permisos/split/snapshot/`verify_run`,
  calidad contextual sin texto privado en diagnósticos, import ligero sin
  `pypdf` ni `fontTools` y ausencia de OCR/red/subprocesos durante la
  recuperación.

Comando de verificación (Python 3.13):

```bash
.venv/bin/python -m unittest discover -s tests/data -v
```

Resultado de la suite de datos tras CORPUS-15: **146 pruebas OK** (138
previas de datos + 8 nuevas de recuperación). También se comprueban
`git diff --check`, el lock offline y la importación ligera de
`mason.data.extractors.pdf_recovery` sin cargar `pypdf` ni `fontTools`. No se
ejecutaron OCR, renderizado, modelos, red ni PDFs externos no sintéticos.

## Límites y decisiones abiertas

- La recuperación es determinista y conservadora; no demuestra fidelidad
  semántica ni orden de lectura geométrico. Un mapeo explícito plausible pero
  erróneo se conserva como evidencia, no se corrige.
- No están soportados CFF/`CIDFontType0`, `FontFile3`, fuentes Type3/bitmap,
  CMaps predefinidos no incrustados distintos de Identity, `usecmap` externo,
  `Form XObject`/anotaciones fuera del contenido de página ni reparación
  estructural (CORPUS-16). Las decisiones de umbrales y familias amplían por
  fixtures verificables, no por heurística.
- `fontTools` no se añadió al proyecto. Si el mantenedor quiere cubrir CFF o
  fuentes TrueType mayores de 256 KiB, deberá decidir dependencia opcional,
  empaquetado sincronizado (`pyproject.toml`/`uv.lock`) y posible aislamiento
  de proceso.
- Sin corpus PDF humano etiquetado no se afirma cobertura universal ni
  calibración de calidad; el gate parcial y `allow_partial_documents` siguen
  vigentes.
